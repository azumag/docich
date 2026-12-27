"""Synthetic month-boundary tests for the zero-sortie audit."""
from __future__ import annotations

import json
import time
from pathlib import Path

from unittest.mock import patch

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku import month_audit as audit
from docich.hanjuku.state.regions import flow as _flow

IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1-abcd1234',
            'generation': 1, 'lease_id': 'synthetic-lease'}
STEP = 1.5


def state(chapter, month, tick, *, launches=0, scope=None, plan=None, world=None, flow=None):
    return {
        'policy': {
            'chapter': chapter,
            'month': month,
            'tick': tick,
            'month_start_tick': 0,
            'month_sorties': {'scope': scope if scope is not None else [chapter, month],
                              'launches': launches},
            'plan': plan if plan is not None else {'orders': {}, 'chart_plan': {}},
            'world': world if world is not None else {
                'garrison': {'S': ['G']}, 'sorties': {}, 'launched_orders': {}, 'gold': 10},
            'flow': flow if flow is not None else {},
            'stats': {},
        },
        'step': tick,
        'decision_trace': dict(IDENTITY),
        'screen_kind': 'map',
        'phase': 'field',
        'bot_version': 'synthetic-v1',
    }


def note(runtime, at, decision='situation_held', **fields):
    row = {'schema': 1, 'event': 'decision', 'at': at, 'decision': decision,
           **IDENTITY, **fields}
    with (runtime / 'hanjuku_decisions.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def run_month(runtime, chapter, month, start, count, *, launches=0, launch_at=None,
              launch_purpose='attack', **kwargs):
    last = None
    for index in range(count):
        at = start + index * STEP
        last = state(chapter, month, index, launches=launches, **kwargs)
        audit.observe(runtime, audit.capture(last), last, [], now=at)
        if launch_at == index:
            note(runtime, at, 'order_launched', chart_step='A:1:M1',
                 purpose=launch_purpose, general='G', target='T')
        else:
            note(runtime, at)
    return last


def boundary(runtime, old, new, at):
    audit.observe(runtime, audit.capture(old), new, [], now=at)


def prepare_zero(runtime):
    """One partial month, one full zero month and its boundary."""
    old = run_month(runtime, 1, '1-1', 1000, 100)
    new = state(1, '1-2', 200, launches=0)
    boundary(runtime, old, new, 1200)
    old = run_month(runtime, 1, '1-2', 1200, 100, launches=0)
    new = state(1, '1-3', 400, launches=0)
    boundary(runtime, old, new, 1380)
    return old, new


def sealed_zero(runtime):
    old, new = prepare_zero(runtime)
    later = state(1, '1-3', 500, launches=0)
    for index in range(5):
        audit.observe(runtime, audit.capture(new), later, [], now=1700 + index * STEP)
        note(runtime, 1700 + index * STEP)
    records = audit.load_incidents(runtime)
    assert len(records) == 1
    return records[0]


def test_full_zero_month_is_recorded_and_does_not_count_as_ok(runtime_dir):
    old, new = prepare_zero(runtime_dir)
    pending = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']
    record = pending['incident']
    assert record['kind'] == 'zero_sortie'
    assert record['confidence'] == 'high'
    assert record['chapter'] == 1 and record['month'] == '1-2'
    assert record['sorties']['confirmed'] == 0
    assert record['sorties']['departures'] == 0
    assert record['month_summary']['observations'] >= audit.MIN_OBSERVATIONS
    assert record['month_summary']['duration_s'] >= audit.MIN_MONTH_SECONDS
    assert record['auto_file'] is True


def test_month_with_a_departure_is_not_recorded(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=1, launch_at=40)
    boundary(runtime_dir, old, state(1, '1-3', 400), 1380)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['last_close']['kind'] == 'ok'
    assert saved['pending'] is None


def test_a_live_preexisting_march_wave_is_not_high_confidence_zero(runtime_dir):
    world = {'garrison': {'S': ['G']},
             'sorties': {'A:old:M1': {'status': 'en_route', 'tick': 0,
                                      'general': 'G', 'target': 'T', 'purpose': 'attack'}},
             'launched_orders': {}, 'gold': 10}
    old = run_month(runtime_dir, 1, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, state(1, '1-2', 200, launches=0, world=world), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0, world=world)
    boundary(runtime_dir, old, state(1, '1-3', 400, launches=0, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'active_march_wave' in record['confidence_reasons']
    assert 'active_march_wave' in record['signals']
    assert record['auto_file'] is False


def test_confirmed_singleton_garrison_zero_month_is_not_auto_filed(runtime_dir):
    # docich#7116: with the country status count equal to the located count,
    # singleton rosters are complete evidence of a resource constraint rather
    # than a roster-cache or dispatch failure the bot could have acted on.
    world = {'garrison': {'S': ['G'], 'T': ['H']}, 'sorties': {},
             'launched_orders': {}, 'gold': 33,
             'country_general_count': {'count': 2}}
    old = run_month(runtime_dir, 1, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, state(1, '1-2', 200, launches=0, world=world), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0, world=world)
    boundary(runtime_dir, old, state(1, '1-3', 400, launches=0, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'garrison_confirmed_singletons' in record['confidence_reasons']
    assert 'no_source' in record['signals']
    assert 'garrison_confirmed_singletons' in record['signals']
    assert record['auto_file'] is False


def test_mismatching_general_count_keeps_singleton_zero_month_actionable(runtime_dir):
    world = {'garrison': {'S': ['G'], 'T': ['H']}, 'sorties': {},
             'launched_orders': {}, 'gold': 33,
             'country_general_count': {'count': 3}}
    old = run_month(runtime_dir, 1, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, state(1, '1-2', 200, launches=0, world=world), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0, world=world)
    boundary(runtime_dir, old, state(1, '1-3', 400, launches=0, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_sortie'
    assert record['confidence'] == 'high'
    assert 'garrison_stale_possible' in record['signals']
    assert record['auto_file'] is True


def test_move_only_month_is_still_zero(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0,
                    launch_at=40, launch_purpose='move')
    boundary(runtime_dir, old, state(1, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_sortie'
    assert record['sorties']['departures'] == 0
    assert record['sorties']['moves'] == 1


def test_unconfirmed_departure_is_recorded_but_not_auto_filed(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0, launch_at=40)
    boundary(runtime_dir, old, state(1, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'unconfirmed_launches'
    assert record['sorties']['confirmed'] == 0
    assert record['sorties']['departures'] == 1
    assert record['auto_file'] is False


def test_first_partial_month_is_skipped(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['last_close']['kind'] == 'skipped'
    assert saved['pending'] is None


def test_stale_ledger_is_recorded_as_unverified(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200, scope=[1, '1-2']), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0, scope=[1, '1-0'])
    boundary(runtime_dir, old, state(1, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert record['confidence'] == 'low'
    assert 'ledger_scope_mismatch' in record['confidence_reasons']
    assert record['sorties']['confirmed'] is None
    assert record['auto_file'] is False


def test_chapter_change_is_skipped_and_next_month_is_partial(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=1, launch_at=10)
    boundary(runtime_dir, old, state(2, '1-1', 400), 1380)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['last_close']['kind'] == 'skipped'
    assert saved['last_close']['confidence'] == 'low'
    assert saved['observed']['started_clean'] is False
    assert saved['pending'] is None


def test_observation_gap_downgrades_a_zero_month(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 100, launches=0)
    # A 100 s outage is longer than the accepted observation gap.
    boundary(runtime_dir, old, state(1, '1-3', 400), 1448.5)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert 'observation_gap' in record['confidence_reasons']
    assert record['auto_file'] is False


def test_short_month_is_not_auto_filed(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    old = run_month(runtime_dir, 1, '1-2', 1200, 60, launches=0)
    boundary(runtime_dir, old, state(1, '1-3', 400), 1300)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert 'short_month' in record['confidence_reasons']


def test_observe_reports_the_sealed_incident_to_the_caller(runtime_dir):
    old, new = prepare_zero(runtime_dir)
    later = state(1, '1-3', 500, launches=0)
    seen = []
    audit.observe(runtime_dir, audit.capture(new), later, [], now=1700,
                  on_sealed=seen.append)
    assert len(seen) == 1
    assert seen[0]['kind'] == 'zero_sortie'
    assert seen[0]['auto_file'] is True


def test_spawn_issue_filer_detaches_with_the_incident_id(runtime_dir, monkeypatch):
    monkeypatch.delenv('DOCICH_DISABLE_ISSUE_FILER', raising=False)
    record = {'auto_file': True, 'incident_id': 'abc123'}
    with patch.object(audit.subprocess, 'Popen') as popen:
        assert audit.spawn_issue_filer(runtime_dir, record) is True
    popen.assert_called_once()
    command = popen.call_args.args[0]
    assert command[:3] == [audit.sys.executable, '-m', 'docich.hanjuku.month_audit']
    assert '--incident' in command and 'abc123' in command
    assert popen.call_args.kwargs['start_new_session'] is True
    assert popen.call_args.kwargs['stdin'] == audit.subprocess.DEVNULL
    assert (runtime_dir / audit.ISSUE_LOG).exists()


def test_spawn_issue_filer_skips_non_auto_file_records(runtime_dir):
    with patch.object(audit.subprocess, 'Popen') as popen:
        assert audit.spawn_issue_filer(runtime_dir, {'auto_file': False,
                                                     'incident_id': 'x'}) is False
    popen.assert_not_called()


def test_spawn_issue_filer_survives_a_process_start_failure(runtime_dir):
    with patch.object(audit.subprocess, 'Popen', side_effect=OSError('no gh')):
        assert audit.spawn_issue_filer(runtime_dir, {'auto_file': True,
                                                     'incident_id': 'x'}) is False


def test_pending_is_sealed_once_and_has_after_window(runtime_dir):
    record = sealed_zero(runtime_dir)
    assert record['after']['complete'] is True
    assert record['after']['early'] is False
    before = len(audit.load_incidents(runtime_dir))
    later = state(1, '1-3', 600, launches=0)
    for index in range(3):
        audit.observe(runtime_dir, audit.capture(later), later, [], now=1800 + index * STEP)
    assert len(audit.load_incidents(runtime_dir)) == before


def test_new_boundary_seals_the_previous_pending_early(runtime_dir):
    prepare_zero(runtime_dir)
    # The 1-3 month closes before the 1-2 after window ends.
    last = state(1, '1-3', 500, launches=0)
    boundary(runtime_dir, last, state(1, '1-4', 600, launches=0), 1500)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['after']['early'] is True
    assert records[0]['month'] == '1-2'


def test_malformed_state_does_not_raise(runtime_dir):
    (runtime_dir / audit.AUDIT_FILE).write_text('{not json', encoding='utf-8')
    value = audit.observe(runtime_dir, None, {'policy': {}}, [], now=1.0)
    assert value is None
    value = audit.observe(runtime_dir, None, state(1, '1-1', 0), [], now=1.0)
    assert value is not None


def test_capture_is_bounded(runtime_dir):
    plan = {'orders': {f'S{i}': 'pending' for i in range(100)},
            'chart_plan': {'orders': [
                {'step': f'S{i}', 'note': 'x' * 400, 'general': 'g' * 100}
                for i in range(100)]}}
    world = {'garrison': {f'C{i}': [f'G{j}' for j in range(100)] for i in range(100)},
             'sorties': {f'S{i}': {'status': 'en_route', 'tick': 0} for i in range(100)},
             'launched_orders': {f'S{i}': {'target': 'T'} for i in range(100)},
             'captured': [f'C{i}' for i in range(100)]}
    value = audit.capture(state(1, '1-1', 10, plan=plan, world=world))
    assert len(value['plan']['orders']) <= 60
    assert len(value['plan']['chart_plan']['orders']) <= audit.MAX_LIST
    assert len(value['world']['garrison']) <= 12
    assert all(len(names) <= 12 for names in value['world']['garrison'].values())
    assert len(value['world']['sorties']) <= audit.MAX_LIST


def _boss_state(chapter=9, month='1-1', tick=0, captured=None):
    value = state(chapter, month, tick)
    value['policy']['captured'] = list(captured if captured is not None else chart.corridor(9))
    value['policy']['boss_cell'] = {'cell': [10, 10], 'chapter': chapter, 'tick': 0}
    return value


def test_boss_phase_is_the_last_boss_target_in_chapter_nine():
    phase = audit._boss_phase(_boss_state()['policy'])
    assert phase['chapter'] == 9
    assert phase['boss_name'] == 'ハデス'
    assert phase['bosses'] == ['ボス']
    missing = _boss_state(captured=list(chart.corridor(9))[:-1])['policy']
    assert audit._boss_phase(missing) is None


def test_boss_phase_generic_chapter_and_defeat():
    chapter = 7
    bosses = set(chart.boss_sites(chapter))
    normal = [name for name in chart.castles(chapter) if name not in bosses]
    value = state(chapter, '1-1', 0)
    value['policy']['captured'] = normal
    assert audit._boss_phase(value['policy'])['bosses'] == ['ボス']
    value['policy']['boss_defeated'] = chapter
    assert audit._boss_phase(value['policy']) is None


def test_boss_phase_ends_when_the_boss_is_owned():
    value = _boss_state()
    value['policy']['captured'] = list(chart.corridor(9)) + ['ボス']
    assert audit._boss_phase(value['policy']) is None


def test_boss_battle_evidence_is_not_only_battle_start():
    value = _boss_state()['policy']
    assert audit._boss_battle_seen(value, [], 9, 'ハデス') is False
    # A measured entry is not a battle panel; it only starts the bounded transition grace.
    assert audit._boss_battle_seen(
        value, [{'decision': 'attack_observed', 'castle': 'ボス'}], 9, 'ハデス') is False
    assert audit._boss_battle_seen(value, [{'decision': 'battle_start', 'enemy': 'ハデス'}],
                                   9, 'ハデス') is True
    value['boss_hp_seen'] = {'hp': 100, 'castle': 'ボス', 'tick': 1}
    assert audit._boss_battle_seen(value, [], 9, 'ハデス') is True
    value['boss_hp_seen'] = None
    value['boss_victories'] = {'ハデス': {'tick': 1}}
    assert audit._boss_battle_seen(value, [], 9, 'ハデス') is True


def test_boss_summon_monster_counts_as_boss_battle_evidence():
    # docich#6410 / g1532 ch5: だいまおう appeared as the opposing summon
    # monster in egg_battle, not as a normal battle_start enemy row.
    row = {'decision': 'egg_battle',
           'observed_metric': {'egg_need': {'enemy_monster': 'ハデス'}}}
    assert audit._rows_boss_battle([row], 9, 'ハデス') is True
    assert audit._boss_battle_seen({}, [row], 9, 'ハデス') is True
    non_boss = {'decision': 'egg_battle',
                'observed_metric': {'egg_need': {'enemy_monster': 'プチデビル'}}}
    assert audit._rows_boss_battle([non_boss], 9, 'ハデス') is False
    # A boss-targeted step by itself still must not count: road encounters
    # use the same step before the measured boss entry.
    step_only = {'decision': 'egg_battle', 'chart_step': 'A:boss:M1'}
    assert audit._rows_boss_battle([step_only], 9, 'ハデス') is False


def test_chapter_four_season_king_battle_counts_as_boss_evidence():
    from docich.hanjuku_map_sources import SEASON_KINGS
    king = sorted(SEASON_KINGS)[0]
    rows = [{'decision': 'battle_start', 'enemy': king}]
    assert audit._rows_boss_battle(rows, 4, '四季王') is True
    # Season kings are chapter 4 evidence only; the same name in another
    # chapter's window must not suppress its boss incident.
    assert audit._rows_boss_battle(rows, 9, 'ハデス') is False


def test_boss_entry_evidence_requires_a_boss_site():
    mem = _boss_state()['policy']
    row = {'decision': 'attack_observed', 'general': 'G1', 'castle': 'ボス',
           'chart_step': 'A:1:1', 'at': 1010.0}
    entry = audit._boss_entry_evidence(mem, [row], 9, 1020.0)
    assert entry == {'at': 1010.0, 'general': 'G1', 'castle': 'ボス',
                     'step': 'A:1:1', 'source': 'decision_log'}
    ordinary = {**row, 'castle': 'オオキク'}
    assert audit._boss_entry_evidence(mem, [ordinary], 9, 1020.0) is None


def _run_boss(runtime, count=401, *, battle_at=None, hp=False,
              live_sortie=False, sortie_age=10, entry_at=None, entry_plan_at=None,
              pursuit=False, pursuit_stale=False):
    for index in range(count):
        at = 1000 + index * STEP
        value = _boss_state(month='1-1', tick=index)
        if pursuit or pursuit_stale:
            pursuit_tick = index - audit.PROGRESS_BOSS_PURSUIT_FRESH_TICKS - 1 \
                if pursuit_stale else index
            value['policy']['boss_wave_generals'] = {'G': {
                'step': 'A:1:M1', 'launched': 0, 'pursuit_tick': pursuit_tick,
            }}
        if hp:
            value['policy']['boss_hp_seen'] = {'hp': 50, 'castle': 'ボス', 'tick': index}
        if entry_plan_at == index:
            value['policy']['plan']['attack'] = {
                'general': 'G1', 'castle': 'ボス', 'side': 'attack',
                'step': 'A:1:1', 'entry_evidence': 'measured_boss_entry',
            }
        if live_sortie:
            value['policy']['tick'] = index + sortie_age
            value['policy']['world']['sorties'] = {
                'boss-en-route': {
                    'status': 'en_route', 'general': 'G1', 'source': 'S',
                    'target': 'ボス', 'purpose': 'attack', 'tick': index,
                },
                'boss-unconfirmed': {
                    'status': 'launched_unconfirmed', 'general': 'G2', 'source': 'S',
                    'target': 'ボス', 'purpose': None, 'tick': index,
                },
            }
            value['policy']['world']['launched_orders'] = {
                'boss-unconfirmed': {
                    'target': 'ボス', 'source': 'S', 'general': 'G2',
                    'purpose': 'attack', 'tick': index,
                },
            }
        records = []
        if entry_at == index:
            records.append({'decision': 'attack_observed', 'general': 'G1',
                            'castle': 'ボス', 'chart_step': 'A:1:1', 'at': at})
        if battle_at == index:
            records.append({'decision': 'battle_start', 'enemy': 'ハデス', 'at': at})
        audit.observe(runtime, audit.capture(value), value, records, now=at)
    return value


def test_boss_phase_without_a_battle_is_recorded_after_the_grace(runtime_dir):
    _run_boss(runtime_dir)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'boss_phase_no_battle'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True
    assert record['boss_phase']['battle_count'] == 0
    assert record['boss_phase']['boss_name'] == 'ハデス'
    assert record['boss_phase']['observed_s'] >= audit.BOSS_NO_BATTLE_SECONDS
    assert 'ボスフェーズでボス戦闘ゼロ' in audit._issue_title(record)
    assert '### ボスフェーズ' in audit.render(record)


def test_ch9_fresh_boss_pursuit_defers_no_battle_only_until_the_wait_cap(runtime_dir):
    _run_boss(runtime_dir, count=500, pursuit=True)
    assert audit.load_incidents(runtime_dir) == []
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['moving_boss_ambush_deferred'] is True

    for index in range(500, 2401):
        at = 1000 + index * STEP
        value = _boss_state(month='1-1', tick=index)
        value['policy']['boss_wave_generals'] = {'G': {
            'step': 'A:1:M1', 'launched': 0, 'pursuit_tick': index,
        }}
        audit.observe(runtime_dir, audit.capture(value), value, [], now=at)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'boss_phase_no_battle'
    assert record['boss_phase']['observed_s'] >= audit.BOSS_MOVING_AMBUSH_WAIT_SECONDS
    assert record['boss_phase']['moving_boss_ambush_wait_capped'] is True
    assert 'moving_boss_wait_capped' in record['signals']


def test_ch9_pursuit_stop_before_the_wait_cap_reports_without_the_cap_marker(runtime_dir):
    _run_boss(runtime_dir, count=500, pursuit=True)
    assert audit.load_incidents(runtime_dir) == []
    for index in range(500, 510):
        at = 1000 + index * STEP
        value = _boss_state(month='1-1', tick=index)
        audit.observe(runtime_dir, audit.capture(value), value, [], now=at)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'boss_phase_no_battle'
    assert record['boss_phase']['moving_boss_ambush_wait_capped'] is False
    assert 'moving_boss_wait_capped' not in record['signals']


def test_ch9_placed_orbit_wave_counts_as_ambush_work_without_a_fresh_probe():
    mem = _boss_state()['policy']
    assert audit._moving_boss_ambush_active(mem) is False
    mem['boss_wave_generals'] = {'G': {'step': 'A:1:M1', 'orbit_cell': [668, 312]}}
    assert audit._moving_boss_ambush_active(mem) is True


def test_ch9_stale_boss_pursuit_does_not_defer_no_battle(runtime_dir):
    _run_boss(runtime_dir, count=500, pursuit_stale=True)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'boss_phase_no_battle'
    assert records[0]['boss_phase']['observed_s'] < audit.BOSS_MOVING_AMBUSH_WAIT_SECONDS


def test_boss_phase_defers_after_measured_entry_then_reports_after_grace(runtime_dir):
    _run_boss(runtime_dir, count=401, entry_at=390)
    assert audit.load_incidents(runtime_dir) == []
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    entry_at = 1000 + 390 * STEP
    assert saved['boss']['entry_observed_at'] == entry_at
    assert saved['boss']['boss_entry_deferred'] is True

    # Keep observing so the grace expires without introducing an observation gap.
    for index in range(401, 471):
        at = 1000 + index * STEP
        value = _boss_state(month='1-1', tick=index)
        audit.observe(runtime_dir, audit.capture(value), value, [], now=at)
        if index < 470:
            assert audit.load_incidents(runtime_dir) == []
    record = audit.load_incidents(runtime_dir)[0]
    entry = record['boss_phase']['boss_entry']
    assert entry['observed_at'] == entry_at
    assert entry['age_s'] == audit.BOSS_ENTRY_BATTLE_GRACE_SECONDS
    assert entry['general'] == 'G1' and entry['castle'] == 'ボス'
    assert '実測突入: G1 / ボス' in audit.render(record)


def test_boss_phase_defers_when_only_the_active_plan_proves_entry(runtime_dir):
    _run_boss(runtime_dir, count=401, entry_plan_at=390)
    assert audit.load_incidents(runtime_dir) == []
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['entry_observed_at'] == 1000 + 390 * STEP
    assert saved['boss']['entry_source'] == 'active_plan'


def test_decision_log_entry_upgrades_active_plan_fallback_timestamp(runtime_dir):
    _run_boss(runtime_dir, count=401, entry_plan_at=390)
    entry_at = 1000 + 390 * STEP
    measured_at = entry_at - STEP
    value = _boss_state(month='1-1', tick=401)
    value['policy']['plan']['attack'] = {
        'general': 'G1', 'castle': 'ボス', 'side': 'attack',
        'step': 'A:1:1', 'entry_evidence': 'measured_boss_entry',
    }
    row = {'decision': 'attack_observed', 'general': 'G1', 'castle': 'ボス',
           'chart_step': 'A:1:1', 'at': measured_at}
    audit.observe(runtime_dir, audit.capture(value), value, [row],
                  now=1000 + 401 * STEP)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['entry_observed_at'] == measured_at
    assert saved['boss']['entry_source'] == 'decision_log'


def test_boss_battle_after_measured_entry_prevents_the_record(runtime_dir):
    _run_boss(runtime_dir, count=401, entry_at=390, battle_at=400)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_incident_signals_use_observed_departures(runtime_dir):
    value = _boss_state()
    current = {
        'chapter': 9, 'boss_name': 'ハデス', 'bosses': ['ボス'],
        'started_at': 1000.0, 'first_tick': 0, 'last_at': 1700.0,
        'last_tick': 400, 'observations': 401, 'max_gap_s': 0.0,
    }
    rows = [
        {'decision': 'order_start', 'chart_step': 'A:1:1', 'at': 1001.0},
        {'decision': 'order_launched', 'chart_step': 'A:1:1', 'at': 1010.0,
         'purpose': 'attack', 'target': 'ボス'},
    ]
    record = audit._build_boss_incident(
        str(runtime_dir), {'identity': IDENTITY}, value, [], 1700.0, current, rows=rows)
    assert record['sorties']['departures'] == 1
    assert 'order_start_without_launch' not in record['signals']


def test_boss_phase_with_a_battle_is_not_recorded(runtime_dir):
    _run_boss(runtime_dir, battle_at=100)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_summon_monster_in_the_decision_log_prevents_the_record(runtime_dir):
    note(runtime_dir, 1000, 'egg_battle',
         observed_metric={'egg_need': {'enemy_monster': 'ハデス'}})
    _run_boss(runtime_dir)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_battle_in_the_decision_log_prevents_the_record(runtime_dir):
    note(runtime_dir, 1000, 'battle_start', enemy='ハデス')
    _run_boss(runtime_dir)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_phase_with_hp_evidence_is_not_recorded(runtime_dir):
    _run_boss(runtime_dir, hp=True)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_render_comment_has_the_boss_line(runtime_dir):
    _run_boss(runtime_dir)
    record = audit.load_incidents(runtime_dir)[0]
    text = audit.render_comment(record)
    assert 'ボス:' in text and 'ハデス' in text
    assert '翌5分' not in text


def test_file_creates_a_boss_issue(runtime_dir):
    _run_boss(runtime_dir)
    gh = FakeGh()
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'created'
    create = [call for call in gh.calls if call[:2] == ['issue', 'create']]
    assert len(create) == 1


def test_boss_phase_leaving_clears_the_tracker(runtime_dir):
    _run_boss(runtime_dir, count=20)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['reported'] is False
    value = _boss_state(tick=20)
    value['policy']['captured'] = list(chart.corridor(9)) + ['ボス']
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1030)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss'] is None
    assert saved['last_boss']['chapter'] == 9


def _camp_record(decision, *, reason='帰還できなかった', event=None, metric=None, general=None):
    return {'decision': decision, 'reason': reason, 'resulting_event': event,
            'observed_metric': metric or {}, 'general': general,
            'screen_kind': 'map', 'at': 1000.0}


def test_camp_terminal_decisions_are_classified():
    failed = audit._camp_event(_camp_record(
        'camp_recall_aborted', reason='野営の帰還指示が上限内に完了しない',
        metric={'stage': 'menu', 'steps': 91}))
    assert failed['kind'] == 'camp_recall_failed'
    assert failed['reason_code'] == 'camp_recall_limit'
    redirect = audit._camp_event(_camp_record(
        'camp_boss_redirect_aborted', event='boss_jump_failed',
        reason='ボスのセルへマーカーを合わせられないため再出撃を取り消す',
        metric={'camp': [60, 60], 'target_cell': [70, 70], 'camp_world': [500, 500],
                'boss_cell': [500, 300], 'castle': 'ボス', 'stage': 'dest', 'steps': 1,
                'screen_kind': 'map_target',
                'y_jump': {'attempt': 2, 'active': False, 'seen': None,
                           'moves': 0, 'wait': 0, 'age': 1, 'last_result': 'view_closed'}}))
    assert redirect['reason_code'] == 'camp_boss_redirect'
    assert redirect['camp_world'] == [500, 500] and redirect['boss_cell'] == [500, 300]
    assert redirect['y_jump']['attempt'] == 2 and redirect['y_jump']['last_result'] == 'view_closed'
    cancelled = audit._camp_event(_camp_record(
        'camp_recall_skipped', reason='可視範囲に自軍城の屋根がなく帰還先を選べない'))
    assert cancelled['kind'] == 'camp_recall_cancelled'
    assert cancelled['reason_code'] == 'camp_no_roof'
    unconfirmed = audit._camp_event(_camp_record(
        'camp_recall_unconfirmed', event='arrival_unconfirmed',
        metric={'castle': 'アルマムーン', 'input_sent': True}))
    assert unconfirmed['kind'] == 'camp_recall_unconfirmed'
    assert unconfirmed['reason_code'] == 'camp_arrival_unconfirmed'
    assert unconfirmed['input_sent'] is True
    dispatch = audit._camp_event(_camp_record(
        'camp_recall_unconfirmed', event='dispatch_unconfirmed',
        reason='帰還の本人・移動・到着を確認できず未確認として保持',
        metric={'castle': 'アルマムーン', 'camp': [134, 120],
                'stage': 'await_dispatch', 'steps': 6,
                'input_sent': False, 'picker_closed': False,
                'escape_move': False}))
    assert dispatch['reason_code'] == 'camp_dispatch_unconfirmed'
    assert dispatch['resulting_event'] == 'dispatch_unconfirmed'
    assert dispatch['stage'] == 'await_dispatch' and dispatch['steps'] == 6
    assert dispatch['camp'] == [134, 120]
    assert dispatch['picker_closed'] is False and dispatch['escape_move'] is False
    assert dispatch['input_receipt_confirmed'] is False
    assert audit._camp_event(_camp_record(
        'camp_recall_unconfirmed', event='dispatch_unconfirmed',
        metric={'escape_move': True})) is None
    escape = audit._camp_event(_camp_record(
        'camp_escape_move_unconfirmed', event='field_move_unconfirmed',
        metric={'escape_move': True, 'camp': [134, 120], 'target_cell': [135, 121],
                'stage': 'await_dispatch', 'steps': 6, 'input_sent': False}))
    assert escape['kind'] == 'camp_escape_move_unconfirmed'
    assert escape['reason_code'] == 'camp_escape_move_unconfirmed'
    assert escape['escape_move'] is True and escape['camp'] == [134, 120]
    assert escape['target_cell'] == [135, 121]
    assert audit._camp_event(_camp_record(
        'camp_escape_move_unconfirmed', event='field_move_unconfirmed',
        metric={'escape_move': False})) is None
    assert audit._camp_event(_camp_record(
        'camp_escape_move_unconfirmed', event='field_move_unconfirmed',
        metric={'escape_move': True, 'status': 'dispatch_preempted',
                'owner_signals': ['identity_mismatch']})) is None
    assert audit._camp_event(_camp_record(
        'camp_escape_move_dispatched', event='field_move_accepted',
        metric={'escape_move': True})) is None
    group = audit._camp_event(_camp_record(
        'camp_group_screen', event='unclassified_screen_closed', reason='未分類'))
    assert group['kind'] == 'camp_recall_cancelled'
    assert group['reason_code'] == 'camp_unclassified_screen'
    assert audit._camp_event(_camp_record('hero_recall_skipped')) is None
    assert audit._camp_event(_camp_record('retreat_recheck_invalidated')) is None


def test_camp_failure_is_recorded_and_titled(runtime_dir):
    value = state(9, '1-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record('camp_recall_aborted', reason='上限', metric={
                      'stage': 'fort_status', 'steps': 91, 'general': 'ヴィーナス',
                      'fort_status_reads': 0, 'fort_status_observations': 90,
                      'fort_list_observations': 2, 'fort_menu_observations': 1,
                      'screen_kind': 'text', 'screen_text': 'しろのなかにいます',
                      'observed_general': 'エピィ'})],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'camp_recall_failed'
    assert record['auto_file'] is True
    assert record['camp_event']['reason_code'] == 'camp_recall_limit'
    assert record['camp_event']['general'] == 'ヴィーナス'
    assert record['camp_event']['fort_status_reads'] == 0
    assert record['camp_event']['fort_status_observations'] == 90
    assert record['camp_event']['screen'] == 'text'
    assert record['camp_event']['observed_general'] == 'エピィ'
    rendered = audit.render(record)
    assert 'キャンプ帰還失敗' in audit._issue_title(record)
    assert '### キャンプ帰還' in rendered
    assert '砦観測: menu 1 / list 2 / status 90 / status一致 0' in rendered
    assert 'しろのなかにいます' in rendered
    assert len(seen) == 1


def test_camp_cancel_and_unconfirmed_are_recorded(runtime_dir):
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record('camp_recall_skipped',
                                reason='可視範囲に自軍城の屋根がなく帰還先を選べない')],
                  now=1000)
    value = state(9, '1-1', 1)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record('camp_recall_unconfirmed', event='arrival_unconfirmed')],
                  now=2000)
    kinds = [row['kind'] for row in audit.load_incidents(runtime_dir)]
    assert kinds == ['camp_recall_cancelled', 'camp_recall_unconfirmed']


def test_camp_dispatch_unconfirmed_issue_renders_stage_and_status(runtime_dir):
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record(
                      'camp_recall_unconfirmed', event='dispatch_unconfirmed',
                      reason='帰還Aの送信receiptを確認できず、送信段階で未確認として保持',
                      metric={'camp': [134, 120], 'castle': None,
                              'stage': 'await_dispatch', 'steps': 6,
                              'input_sent': False, 'picker_closed': False,
                              'input_receipt_confirmed': False,
                              'escape_move': False, 'interrupted': False})],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    event = record['camp_event']
    assert event['reason_code'] == 'camp_dispatch_unconfirmed'
    assert event['resulting_event'] == 'dispatch_unconfirmed'
    assert event['stage'] == 'await_dispatch' and event['steps'] == 6
    assert event['input_receipt_confirmed'] is False
    body = audit.render(record)
    assert 'status: dispatch_unconfirmed' in body
    assert 'escape_move: False' in body
    assert 'input_receipt_confirmed: False' in body


def test_camp_escape_move_failure_has_a_separate_issue_kind(runtime_dir):
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record(
                      'camp_escape_move_unconfirmed', event='field_move_unconfirmed',
                      reason='崖離脱のフィールド移動の送信・画面遷移を確認できず',
                      metric={'camp': [134, 120], 'castle': None,
                              'stage': 'await_dispatch', 'steps': 6,
                              'target_cell': [135, 121],
                              'input_sent': False, 'picker_closed': False,
                              'escape_move': True, 'interrupted': False})],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'camp_escape_move_unconfirmed'
    assert '野営の崖離脱移動未確認' in audit._issue_title(record)
    assert '### 野営の崖離脱移動' in audit.render(record)
    assert 'target_cell: [135, 121]' in audit.render(record)
    assert '- 崖離脱: unconfirmed / camp_escape_move_unconfirmed' in audit.render_comment(record)


def test_camp_repeat_is_cooled_down(runtime_dir):
    value = state(9, '1-1', 0)
    record = _camp_record('camp_recall_skipped',
                          reason='可視範囲に自軍城の屋根がなく帰還先を選べない')
    for now in (1000, 1100):
        audit.observe(runtime_dir, audit.capture(value), value, [record], now=now)
    assert len(audit.load_incidents(runtime_dir)) == 1
    audit.observe(runtime_dir, audit.capture(value), value, [record],
                  now=1000 + audit.CAMP_ISSUE_COOLDOWN_SECONDS + 1)
    assert len(audit.load_incidents(runtime_dir)) == 2


def _sortie_record(decision, *, reason=None, deviation=None, metric=None,
                   general=None, step='A:1:1', variant=None, event=None):
    return {'decision': decision, 'reason': reason, 'deviation_reason': deviation,
            'observed_metric': metric or {}, 'general': general,
            'chart_step': step, 'strategy_variant': variant,
            'resulting_event': event, 'screen_kind': 'map', 'at': 1000.0}


def test_sortie_terminal_decisions_are_classified():
    failed = audit._sortie_event(_sortie_record(
        'sortie_launch_failed', reason='出撃確定後に部隊が現れない',
        metric={'misses': 6}, general='キャンディー'))
    assert failed['kind'] == 'sortie_failed'
    assert failed['reason_code'] == 'sortie_launch_not_observed'
    assert failed['general'] == 'キャンディー'
    order = audit._sortie_event(_sortie_record(
        'order_failed', deviation='出撃元で決定しても城メニューが3回開かない'))
    assert order['kind'] == 'sortie_failed'
    assert order['reason_code'] == 'sortie_source_menu'
    cancelled = audit._sortie_event(_sortie_record('sortie_cancelled_observed'))
    assert cancelled['kind'] == 'sortie_cancelled'
    assert cancelled['reason_code'] == 'sortie_unit_stayed'
    retry = audit._sortie_event(_sortie_record(
        'situation_held', variant='attack_retry_exhausted'))
    assert retry['kind'] == 'sortie_failed'
    assert retry['reason_code'] == 'sortie_retry_exhausted'
    assert audit._sortie_event(_sortie_record('sortie_launch_unverified')) is None
    assert audit._sortie_event(_sortie_record('order_retry')) is None
    assert audit._sortie_event(_sortie_record('situation_held')) is None
    assert audit._sortie_event(_sortie_record(
        'sortie_actor_missing', deviation='デュオニソスが出撃一覧に見えない')) is None


def test_a_prelaunch_stale_actor_read_is_not_a_sortie_incident(runtime_dir):
    """docich#7098: the refuted actor retired the unsent order before any
    departure input; it must force replanning without becoming sortie_failed."""
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_actor_missing',
                                  deviation='デュオニソスが出撃一覧に見えない')],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_sortie_failure_is_recorded_and_titled(runtime_dir):
    value = state(9, '1-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_launch_failed',
                                  reason='出撃確定後に部隊が現れない',
                                  metric={'misses': 6}, general='キャンディー')],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'sortie_failed'
    assert record['auto_file'] is True
    assert record['sortie_event']['general'] == 'キャンディー'
    assert '出撃失敗' in audit._issue_title(record)
    assert '### 出撃失敗 / キャンセル' in audit.render(record)
    assert len(seen) == 1


def test_cancel_after_a_launch_in_the_month_is_not_filed(runtime_dir):
    # docich#5136 (owner 2026-11-23): 同じ月に発射が成立しているキャンセルは
    # 再試行が効いた一過性の事象であり、停滞として起票しない。
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ヘスティア')],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_cancel_without_any_launch_is_still_filed(runtime_dir):
    value = state(9, '1-1', 0, launches=0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ヘスティア')],
                  now=1000)
    assert audit.load_incidents(runtime_dir)[0]['kind'] == 'sortie_cancelled'


def test_cancel_projects_target_castle_loss_timing(runtime_dir):
    # docich#7530: キャンセル対象城の失陥がキャンセル前に観測されていた場合、
    # 起票証拠に所有変化と時差が投影され、VM の生ログを追わずに
    # 「目的地陥落によるゲーム正当キャンセル」かどうかを判別できる。
    value = state(9, '1-1', 0, launches=0)
    note(runtime_dir, 950, 'castle_lost_observed', castle='ボス城')
    note(runtime_dir, 960, 'castle_owned_observed', castle='他城')
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ココット',
                                  metric={'target': 'ボス城'})],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    events = record['sortie_event'].get('castle_events')
    assert len(events) == 1
    assert events[0]['decision'] == 'castle_lost_observed'
    assert events[0]['castle'] == 'ボス城'
    assert events[0]['role'] == 'target'
    assert events[0]['seconds_before_cancel'] == pytest.approx(50, abs=1)
    assert '城所有の変化' in audit.render(record)


def test_cancel_without_castle_events_has_no_projection(runtime_dir):
    value = state(9, '1-1', 0, launches=0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ココット',
                                  metric={'target': 'ボス城'})],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert 'castle_events' not in record['sortie_event']
    assert '城所有の変化' not in audit.render(record)


def test_stale_unverified_cancel_reconciliation_is_not_filed(runtime_dir):
    world = {'garrison': {'S': ['G']}, 'launched_orders': {}, 'gold': 10,
             'sorties': {'A:1:1': {'status': 'cancelled', 'general': 'ヘスティア',
                                    'purpose': None, 'tick': 0,
                                    'target': 'ボス'}}}
    value = state(9, '1-1', 349, launches=0, world=world)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ヘスティア')],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_fresh_purposeful_cancel_is_still_filed(runtime_dir):
    world = {'garrison': {'S': ['G']}, 'launched_orders': {}, 'gold': 10,
             'sorties': {'A:1:1': {'status': 'cancelled', 'general': 'ヘスティア',
                                    'purpose': 'attack', 'age_ticks': 20,
                                    'target': 'ボス'}}}
    value = state(9, '1-1', 0, launches=0, world=world)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='ヘスティア')],
                  now=1000)
    assert audit.load_incidents(runtime_dir)[0]['kind'] == 'sortie_cancelled'


def test_failed_order_in_a_month_that_launched_is_not_high(runtime_dir):
    # docich#5162 (owner 2026-11-23): 同月に発射が成立している単発の失敗は
    # high で起票せず、台帳に medium として残す（0 発射の月は high のまま）。
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='出撃要求が送信・受理されない')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['sortie_event']['reason_code'] == 'sortie_order_unaccepted'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['sortie_month_launched']


def test_failed_order_without_a_launch_stays_high(runtime_dir):
    value = state(9, '1-1', 0, launches=0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='出撃要求が送信・受理されない')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_unaccepted_order_with_stale_month_scope_stays_high(runtime_dir):
    value = state(9, '1-1', 0, launches=2, scope=[9, '1-0'])
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='出撃要求が送信・受理されない')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_confirmed_launch_failure_stays_high_even_if_month_launched(runtime_dir):
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_launch_failed',
                                  reason='出撃確定後に部隊が現れない',
                                  metric={'misses': 6})],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_exhausted_battle_retry_stays_high_even_if_month_launched(runtime_dir):
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('situation_held', variant='attack_retry_exhausted')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_retry_exhausted_identity_is_backfilled_from_launched_order(runtime_dir):
    step = 'A:3d1e5d29:Mc7fc03'
    value = state(11, '15-10', 0, launches=2)
    value['policy']['plan']['chart_plan'] = {
        'request_id': '53c04353b1719ad7',
        'orders': [{'step': 'A:53c04353:M9ba530', 'purpose': 'attack',
                    'general': '別将', 'source': '別城', 'target': '別目標'}],
    }
    value['policy']['world']['launched_orders'] = {step: {
        'general': 'フェデリーニ', 'source': 'タタール', 'target': 'クラボニア',
        'purpose': 'attack'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('situation_held', step=step,
                                  variant='attack_retry_exhausted')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    event = record['sortie_event']
    assert event['step'] == step
    assert event['general'] == 'フェデリーニ'
    assert event['source'] == 'タタール'
    assert event['target'] == 'クラボニア'
    assert event['purpose'] == 'attack'
    assert (event['general'], event['target']) != (None, None)


def test_other_order_failure_stays_high_even_if_month_launched(runtime_dir):
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='出撃元で決定しても城メニューが3回開かない')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_unknown_order_failure_stays_high_even_if_month_launched(runtime_dir):
    value = state(9, '1-1', 0, launches=2)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='unexpected order failure')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['sortie_event']['reason_code'] == 'sortie_order_failed'
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []


def test_egg_drop_only_loss_is_not_high_confidence(runtime_dir):
    # docich#5165: 卵落とし型しか残っていない敗北は、署名未校正の検出限界として
    # medium に留める（実際に札を無駄にした証拠ではない）。
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['イッテツーン'], 'cards_used': [],
                                    'ally_hp': 0, 'enemy_hp': 40}, general='エピィ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']


def test_reveal_failed_remaining_cards_are_not_high_confidence(runtime_dir):
    # The egg-battle flow already proved the card rows could not be revealed.
    # Those leftovers are a detection limit, not proof the bot skipped a usable
    # card. Use non-egg-drop cards so the reveal failure is the only uncertainty.
    value = state(3, '7-1', 0)
    step = 'A:1:1'
    note(runtime_dir, 998.0, 'battle_summon_card_reveal_failed', chart_step=step,
         card='クースカン', observed_metric={'cards_left': ['クースカン']})
    record = _battle_record('battle_result', outcome='loss', step=step,
                            metric={'cards_selected': ['ビッグウェイブ', 'ビッグウェイブ', 'クースカン'],
                                    'cards_used': [],
                                    'cards_unclassified': ['ビッグウェイブ', 'ビッグウェイブ'],
                                    'ally_hp': 0, 'enemy_hp': 100}, general='セミヨン')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    assert incident['battle_event']['cards_unrevealed'] == ['クースカン']
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'no_incident'


def test_an_older_fights_reveal_failure_does_not_hide_the_next_loss(runtime_dir):
    # A march can win one road fight and immediately lose the next on the same
    # chart step. The first fight's reveal failure is not evidence about cards
    # still readable in the second fight.
    value = state(3, '7-1', 0)
    step = 'A:1:1'
    note(runtime_dir, 970.0, 'battle_summon_card_reveal_failed', chart_step=step,
         card='クースカン', observed_metric={'cards_left': ['クースカン']})
    note(runtime_dir, 980.0, 'battle_result', chart_step=step)
    record = _battle_record('battle_result', outcome='loss', step=step,
                            metric={'cards_selected': ['ビッグウェイブ', 'ビッグウェイブ', 'クースカン'],
                                    'cards_used': [],
                                    'cards_unclassified': ['ビッグウェイブ', 'ビッグウェイブ'],
                                    'ally_hp': 0, 'enemy_hp': 100}, general='セミヨン')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'
    assert 'cards_unrevealed' not in incident['battle_event']


def test_plain_card_loss_stays_high_confidence(runtime_dir):
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['クースカン'], 'cards_used': [],
                                    'ally_hp': 0, 'enemy_hp': 40}, general='エピィ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'


def test_unclassified_only_card_loss_is_not_high_confidence(runtime_dir):
    # docich#5158: 選択したが使用告知の署名が未校正で確定できない札だけが残る敗北は、
    # 検出限界シグナルとして medium に留める。
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ブラッキー'], 'cards_used': [],
                                    'cards_unclassified': ['ブラッキー'],
                                    'ally_hp': 0, 'enemy_hp': 40}, general='エピィ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']


def test_unclassified_only_card_retreat_is_not_filed(runtime_dir):
    # docich#5192/#5194: 退却経路でも、選択したが告知署名未校正で使用未確認の札
    # だけが残る場合は medium に降格し、既定の min_confidence='high' では起票しない。
    # #5158/#5181 の降格は敗北 (battle_result) のみをカバーしていたが、退却の
    # battle_retreat_preempted_card が cards_unclassified を emit するようになり
    # 同じ降格が発火する。#5192 同様 HP 12（即死帯の外）で残り 1 枚の帳簿。
    value = state(2, '4-5', 0)
    record = _battle_record(
        'battle_retreat_preempted_card', card='ノリウツール',
        metric={'ally_hp': 12, 'enemy_hp': 15, 'card_confirmation': 'unclassified',
                'cards_selected': ['ノリウツール', 'ノリウツール'],
                'cards_used': ['ノリウツール'],
                'cards_unclassified': ['ノリウツール']}, general='ヘラ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['kind'] == 'battle_retreat_with_resources'
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    # 降格後は既定の high 閾値で起票対象外になる。
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'no_incident'


def test_plain_card_retreat_stays_high_and_filed(runtime_dir):
    # 対照: 通常の残り札（使用未確認ではない）の退却は high のまま起票する。
    value = state(2, '4-5', 0)
    record = _battle_record(
        'battle_retreat_preempted_card', card='クースカン',
        metric={'ally_hp': 12, 'enemy_hp': 15, 'card_confirmation': 'unclassified',
                'cards_selected': ['クースカン'], 'cards_used': []}, general='ヘラ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'created'


def test_unclassified_card_beside_a_plain_card_stays_high(runtime_dir):
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ブラッキー', 'クースカン'],
                                    'cards_used': [],
                                    'cards_unclassified': ['ブラッキー'],
                                    'ally_hp': 0, 'enemy_hp': 40}, general='エピィ')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'


def test_one_survival_attempt_does_not_cover_duplicate_remaining_cards(runtime_dir):
    # docich#5198: one attempted copy plus its overlapping unclassified receipt
    # cannot account for the other identical selection-copy episodes. Even after
    # collapsing the one retry lineage, several copies have no attempt evidence,
    # so keep the loss high confidence.
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ノリウツール'] * 5,
                                    'cards_used': [],
                                    'cards_attempted': ['ノリウツール'],
                                    'cards_spend_retry': ['ノリウツール'],
                                    'cards_unclassified': ['ノリウツール'],
                                    'cards_uncertain': True,
                                    'ally_hp': 0, 'enemy_hp': 43}, general='セルリアク')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'


def test_announce_retry_duplicate_selection_is_one_unconfirmed_copy(runtime_dir):
    # docich#6777: cards_selected is an action ledger. Two entries plus one
    # bounded announce retry are the same unconfirmed physical card being
    # re-selected, not high-confidence proof that two copies were left unused.
    value = state(6, '6-2', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ノリウツール', 'ノリウツール'],
                                    'cards_used': [],
                                    'cards_attempted': [],
                                    'cards_spend_retry': ['ノリウツール'],
                                    'cards_spend_attempts': {'ノリウツール': 1},
                                    'cards_unclassified': ['ノリウツール'],
                                    'ally_hp': 0, 'enemy_hp': 43}, general='ラズベリー')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    battle = incident['battle_event']
    assert battle['cards_remaining'] == ['ノリウツール']
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'no_incident'


def test_all_survival_attempted_duplicate_cards_are_unconfirmed(runtime_dir):
    # Every remaining copy has an attempt receipt. The attempted and
    # unclassified ledgers overlap, so they must not be added together.
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ノリウツール'] * 5,
                                    'cards_used': [],
                                    'cards_attempted': ['ノリウツール'] * 5,
                                    'cards_spend_retry': ['ノリウツール'],
                                    'cards_unclassified': ['ノリウツール'],
                                    'cards_uncertain': True,
                                    'ally_hp': 0, 'enemy_hp': 43}, general='セルリアク')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    battle = incident['battle_event']
    assert battle['cards_attempted'] == ['ノリウツール'] * 5
    assert battle['cards_unclassified'] == ['ノリウツール']
    assert '消費未確認の使用試行' in audit.render(incident)


def test_survival_attempted_card_beside_a_plain_card_stays_high(runtime_dir):
    # 試行済みでない残存が混ざる敗北は従来どおり high で起票する。
    value = state(9, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'cards_selected': ['ノリウツール', 'クースカン'],
                                    'cards_used': [],
                                    'cards_attempted': ['ノリウツール'],
                                    'ally_hp': 0, 'enemy_hp': 43}, general='セルリアク')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'high'


def test_sortie_cancel_is_recorded(runtime_dir):
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('sortie_cancelled_observed', general='カシス')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'sortie_cancelled'
    assert '出撃キャンセル' in audit._issue_title(record)


def test_sortie_repeat_is_cooled_down(runtime_dir):
    value = state(9, '1-1', 0)
    record = _sortie_record('order_failed', deviation='城メニューが開かない')
    for now in (1000, 1100):
        audit.observe(runtime_dir, audit.capture(value), value, [record], now=now)
    assert len(audit.load_incidents(runtime_dir)) == 1
    audit.observe(runtime_dir, audit.capture(value), value, [record],
                  now=1000 + audit.SORTIE_ISSUE_COOLDOWN_SECONDS + 1)
    assert len(audit.load_incidents(runtime_dir)) == 2



def test_sortie_order_failure_skips_move_orders(runtime_dir):
    value = state(9, '1-1', 0,
                  plan={'orders': {}, 'chart_plan': {'orders': [
                      {'step': 'A:1:1', 'purpose': 'move', 'target': 'X'}]}})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_sortie_record('order_failed', deviation='城メニューが開かない')],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_interim_move_order_failure_is_skipped_from_record_purpose(runtime_dir):
    # Interim orders are absent from chart_plan; the terminal record must carry
    # the purpose so the existing non-sortie exclusion still applies.
    value = state(3, '6-2', 0,
                  plan={'orders': {}, 'chart_plan': {'orders': []}})
    record = _sortie_record(
        'order_failed', deviation='移動元に残す将軍がいない',
        step='I:743437:328a9db8')
    record.update(purpose='move', general='アテナ',
                  source='パタゴーヌ', target='アルマムーン')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_interim_attack_order_failure_is_still_filed(runtime_dir):
    value = state(3, '6-2', 0,
                  plan={'orders': {}, 'chart_plan': {'orders': []}})
    record = _sortie_record(
        'order_failed', deviation='城メニューが開かない',
        step='I:123456:abcdef')
    record.update(purpose='attack', target='敵城')
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['sortie_event']['purpose'] == 'attack'

def _battle_record(decision, *, outcome=None, metric=None, general=None,
                   choice=None, card=None, step='A:1:1'):
    return {'decision': decision, 'outcome': outcome, 'observed_metric': metric or {},
            'general': general, 'choice': choice, 'card': card,
            'chart_step': step, 'reason': 'battle result', 'at': 1000.0}


def test_a_ledger_egg_count_counts_only_when_no_egg_battle_was_entered():
    # owner 2026-11-26 (option B): 台帳は実残数ではないが、その戦闘で卵戦に
    # 入っていないなら「使わなかった」証拠にはなる。判別用に egg_ledger_only を
    # 立てて起票する（旧: 台帳だけでは起票しない）。
    ledger_only = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 4, 'egg_uses_source': 'ledger',
                'ally_hp': 0, 'enemy_hp': 40}, general='キッシュ'))
    assert ledger_only is not None
    assert ledger_only['resources'] == ['egg']
    assert ledger_only['egg_ledger_only'] is True

    entered = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 4, 'egg_uses_source': 'ledger', 'egg_battle': True,
                'ally_hp': 0, 'enemy_hp': 40}, general='キッシュ'))
    assert entered is None or entered['resources'] == []

    # A record without the provenance field keeps the existing behaviour.
    legacy = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 2, 'ally_hp': 0, 'enemy_hp': 40}, general='バゲット'))
    assert legacy['kind'] == 'battle_loss_with_resources'
    assert legacy['resources'] == ['egg']


def test_retreat_ledger_egg_with_unavailable_menu_is_not_a_resource():
    # docich#6795: the retreat selection happens after battle_menu_step has
    # already measured the ordinary menu.  A positive egg count there is only
    # the stale ledger; the grey/absent egg row is negative evidence, not an
    # egg left behind.
    event = audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'egg_uses': 1, 'egg_uses_source': 'ledger',
                'egg_menu_unavailable_seen': True,
                'egg_white_seen': False, 'egg_selected': 0,
                'ally_hp': 8, 'enemy_hp': 66}, general='チキータ'))
    assert event is None


def test_retreat_predecessor_egg_battle_is_not_a_leftover_resource():
    event = audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'egg_uses': 4, 'egg_uses_source': 'ledger',
                'egg_selected': 1, 'egg_summon_seen': True, 'egg_battle': True,
                'egg_white_seen': False, 'egg_menu_unavailable_seen': False,
                'ally_hp': 5, 'enemy_hp': 37}, general='オレガノ'))
    assert event is None


def test_battle_resource_events_are_classified():
    loss_egg = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 2, 'ally_hp': 0, 'enemy_hp': 40}, general='バゲット'))
    assert loss_egg['kind'] == 'battle_loss_with_resources'
    assert loss_egg['resources'] == ['egg']
    loss_card = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'cards_selected': ['A', 'B'], 'cards_used': ['A'],
                'ally_hp': 0, 'enemy_hp': 40}))
    assert loss_card['kind'] == 'battle_loss_with_resources'
    assert loss_card['resources'] == ['card']
    assert loss_card['cards_remaining'] == ['B']
    used = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'cards_selected': ['A'], 'cards_used': ['A'],
                'ally_hp': 0, 'enemy_hp': 40}))
    assert used is None
    win = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='win', metric={'egg_uses': 2}))
    assert win is None
    retreat = audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'egg_uses': 2, 'ally_hp': 5, 'enemy_hp': 50}, general='ブラウニー'))
    assert retreat['kind'] == 'battle_retreat_with_resources'
    assert retreat['resources'] == ['egg']
    preempted = audit._battle_resource_event(_battle_record(
        'battle_retreat_preempted_card', card='クースカン',
        metric={'ally_hp': 12, 'enemy_hp': 41}, general='マフィン'))
    assert preempted['resources'] == ['card']
    # docich#5101: the remaining-card alert keeps firing (the retreat with a
    # card left is the signal), but the record now says whether the card was
    # already tried, so triage can separate a failed spend attempt from a card
    # that was never used.
    attempted = audit._battle_resources(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 55, 'enemy_hp': 63,
                'cards_selected': ['イッテツーン'], 'cards_used': [],
                'cards_attempted': ['イッテツーン'],
                'cards_spend_retry': ['イッテツーン']}, general='アニス'))
    assert attempted['cards_remaining'] == ['イッテツーン']
    assert attempted['cards_attempted'] == ['イッテツーン']
    assert attempted['cards_spend_retry'] == ['イッテツーン']
    assert audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 55, 'enemy_hp': 63,
                'cards_selected': ['イッテツーン'], 'cards_used': []},
        general='アニス'))['resources'] == ['card']
    # docich#5130 (owner 2026-11-23): 即死帯では札を使わず退却するのが設計。
    # その退却を「資源を残した無駄」として起票しない。
    for floor_hp in (1, 2, 4):
        assert audit._battle_resource_event(_battle_record(
            'battle_hero_retreat_select', choice='たいきゃく',
            metric={'ally_hp': floor_hp, 'enemy_hp': 8,
                    'cards_selected': ['クースカン'], 'cards_used': []},
            general='リースリング')) is None
    # 即死帯の外では従来どおり起票する。
    assert audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 5, 'enemy_hp': 8,
                'cards_selected': ['クースカン'], 'cards_used': []},
        general='リースリング'))['resources'] == ['card']
    # docich#5165: 卵落とし型の残り札は「消費確定不能」として区別する。
    # v129 の安全則（敵HP低下では消費を確定しない）は変えない。
    egg_drop = audit._battle_resources(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 30, 'enemy_hp': 20,
                'cards_selected': ['イッテツーン'], 'cards_used': []}))
    assert egg_drop['cards_remaining'] == ['イッテツーン']
    assert egg_drop['cards_unconfirmed_egg_drop'] == ['イッテツーン']
    plain = audit._battle_resources(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 30, 'enemy_hp': 20,
                'cards_selected': ['クースカン'], 'cards_used': []}))
    assert plain['cards_remaining'] == ['クースカン']
    assert plain['cards_unconfirmed_egg_drop'] == []
    event = audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 30, 'enemy_hp': 20,
                'cards_selected': ['イッテツーン'], 'cards_used': []}))
    assert event['cards_unconfirmed_egg_drop'] == ['イッテツーン']
    # docich#5117: 実一覧で不在が確認できた札は、残り札として起票しない。
    assert audit._battle_resource_event(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 16, 'enemy_hp': 4,
                'cards_selected': ['クースカン'], 'cards_used': [],
                'cards_missing': ['クースカン']}, general='ライム')) is None
    mixed = audit._battle_resources(_battle_record(
        'battle_hero_retreat_select', choice='たいきゃく',
        metric={'ally_hp': 16, 'enemy_hp': 4,
                'cards_selected': ['クースカン', 'イッテツーン'],
                'cards_used': [], 'cards_missing': ['クースカン']}))
    assert mixed['cards_remaining'] == ['イッテツーン']
    assert mixed['cards_missing'] == ['クースカン']
    assert audit._battle_resource_event(_battle_record(
        'battle_egg_before_retreat', metric={'egg_uses': 2})) is None


def test_battle_loss_with_egg_is_recorded_and_titled(runtime_dir):
    value = state(10, '1-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'egg_uses': 2, 'ally_hp': 0,
                                          'enemy_hp': 40}, general='バゲット')],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'battle_loss_with_resources'
    assert record['auto_file'] is True
    assert '卵を残して敗北' in audit._issue_title(record)
    assert '### 戦闘結果' in audit.render(record)
    assert len(seen) == 1


def test_battle_retreat_with_card_is_recorded(runtime_dir):
    value = state(10, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_retreat_preempted_card',
                                  card='クースカン',
                                  metric={'ally_hp': 12, 'enemy_hp': 41},
                                  general='マフィン')], now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'battle_retreat_with_resources'
    assert '切り札を残して退却' in audit._issue_title(record)


def test_battle_resource_repeat_is_cooled_down(runtime_dir):
    value = state(10, '1-1', 0)
    record = _battle_record('battle_result', outcome='loss',
                            metric={'egg_uses': 2, 'ally_hp': 0, 'enemy_hp': 40})
    for now in (1000, 1100):
        audit.observe(runtime_dir, audit.capture(value), value, [record], now=now)
    assert len(audit.load_incidents(runtime_dir)) == 1
    audit.observe(runtime_dir, audit.capture(value), value, [record],
                  now=1000 + audit.BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS + 1)
    assert len(audit.load_incidents(runtime_dir)) == 2


def _boss_entry(general, *, at=1000.0, castle='ボス', step='A:1:boss'):
    return {'decision': 'attack_observed', 'general': general, 'castle': castle,
            'chart_step': step, 'at': at,
            'observed_metric': {'general': general,
                                'message': f'{general}しょうぐんがボスじょうにせめこんだ!!'},
            'reason': '実測済みのボス城突入文と出撃将軍が一致'}


def _boss_kinds(runtime_dir):
    return [r['kind'] for r in audit.load_incidents(runtime_dir)
            if r.get('kind') == 'boss_entry_eggs_unused']


def test_boss_entry_with_eggs_and_no_summon_decision_is_recorded(runtime_dir):
    # g1373 2026-11-29 アテナ: スーパーエッグ4個でボスへ突入したが battle_start /
    # battle_result が一件も出ず、卵使用の決定もないまま終わった。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')],
                  now=1000, on_sealed=seen.append)
    assert _boss_kinds(runtime_dir) == []
    value['policy']['tick'] = 20
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1,
                  on_sealed=seen.append)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    record = records[0]
    assert record['auto_file'] is True
    event = record['battle_event']
    assert (event['general'], event['egg_uses'], event['egg_source']) == (
        'アテナ', 4, 'egg_uses_ledger')
    assert event['ally_hp'] is None and event['outcome'] == 'ended_unobserved'
    title = audit._issue_title(record)
    assert 'ボス戦で卵を使わず終了' in title and 'アテナ' in title
    assert '敗北' not in title
    assert '勝敗は未観測' in audit.render(record)


def test_boss_entry_reads_eggs_from_status_when_the_ledger_lost_them(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    _flow(value['policy'])['post_month_status_last'] = {'statuses': {
        'アテナ': {'egg': 'スーパーエッグ', 'uses': 4, 'broken': False}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS)
    record = [r for r in audit.load_incidents(runtime_dir)
              if r.get('kind') == 'boss_entry_eggs_unused'][0]
    assert record['battle_event']['egg_source'] == 'post_month_status_last'


def test_boss_entry_dirty_ledger_count_is_not_measured_positive(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    value['policy']['egg_recheck'] = ['アテナ']
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_measured_zero_or_broken_egg_is_not_measured_positive(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    value['policy']['egg_memory'] = {
        'アテナ': {'egg': 'スーパーエッグ', 'uses': 0, 'present': True,
                   'broken': False, 'observed_tick': 9, 'source': 'status'},
        'リーキ': {'egg': 'スーパーエッグ', 'uses': 4, 'present': True,
                  'broken': True, 'observed_tick': 9, 'source': 'status'},
    }
    value['policy']['egg_uses']['リーキ'] = 4
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), _boss_entry('リーキ', at=1001.0)], now=1001)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_without_measured_eggs_is_not_recorded(runtime_dir):
    # ピスタチオ / マンゴスチン: egg None と灰色の卵行。卵なしを「使わなかった」と
    # 数えない。台帳にもステータスにも卵がない将軍も同じ。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    _flow(value['policy'])['post_month_status_last'] = {'statuses': {
        'ピスタチオ': {'egg': None, 'uses': None, 'broken': False}}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('ピスタチオ'), _boss_entry('マンゴスチン', at=1001.0)], now=1001)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_with_a_summon_decision_is_not_recorded(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    use = {'decision': 'egg_choice_select', 'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_non_boss_castle_and_cleared_boss_are_ignored(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    cleared = {'decision': 'victory_menu_advance', 'at': 1100.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ', castle='カルーン')], now=1001)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ', at=1002.0), cleared], now=1101)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_inside_the_window_waits_and_parallel_entries_expire_independently(runtime_dir):
    # docich#6703: chapter-12 boss waves can enter in parallel. A second entry
    # must not overwrite the first window before its own egg-use evidence arrives.
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4, 'リーキ': 4}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS - 10)
    assert _boss_kinds(runtime_dir) == []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('リーキ', at=1300.0, step='A:1:boss2')], now=1300)
    assert _boss_kinds(runtime_dir) == []
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1601)
    assert _boss_kinds(runtime_dir) == ['boss_entry_eggs_unused']
    assert audit.load_incidents(runtime_dir)[0]['battle_event']['general'] == 'アテナ'
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1901)
    assert _boss_kinds(runtime_dir) == ['boss_entry_eggs_unused'] * 2
    assert [r['battle_event']['general'] for r in audit.load_incidents(runtime_dir)] == ['アテナ', 'リーキ']


def test_boss_entry_monthly_scan_time_does_not_consume_the_window(runtime_dir):
    # docich#7295: the month-end scan can occupy the map for longer than the
    # whole 600-second boss-entry window. That suspended foreground time is not
    # an opportunity to use a card, so it must not produce an unused-card incident.
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    _flow(value['policy'])['post_month_status'] = {'stage': 'scan', 'statuses': {}}
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1200)

    _flow(value['policy']).pop('post_month_status')
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1800)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1900)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=2299)
    assert _boss_kinds(runtime_dir) == []

    audit.observe(runtime_dir, audit.capture(value), value, [], now=2300)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['observed_seconds'] == 600.0


def test_boss_entry_created_during_monthly_scan_starts_with_zero_active_seconds(runtime_dir):
    # docich#7342: an entry first observed while the month-end foreground owns
    # the map must not fall back to wall-clock age when the foreground clears.
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    _flow(value['policy'])['post_month_status'] = {'stage': 'scan', 'statuses': {}}
    audit.observe(runtime_dir, audit.capture(value), value, [], now=999)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ', at=1000.0)], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1500)

    _flow(value['policy']).pop('post_month_status')
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1600)
    assert _boss_kinds(runtime_dir) == []


def test_parallel_boss_entries_match_resource_use_by_their_own_step(runtime_dir):
    # The failing g1635 shape: フリオニール's egg evidence belonged to his boss
    # sortie even while the next boss-wave order was already active elsewhere.
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4, 'リーキ': 4}
    foreign_entry = _boss_entry('アテナ', at=1000.0, step='A:1:boss-a')
    matched_entry = _boss_entry('リーキ', at=1100.0, step='A:1:boss-b')
    use = {'decision': 'egg_choice_select', 'chart_step': 'A:1:boss-b',
           'at': 1150.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [foreign_entry, matched_entry, use], now=1151)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1751)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['general'] == 'アテナ'
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1851)
    assert len([r for r in audit.load_incidents(runtime_dir)
                if r.get('kind') == 'boss_entry_eggs_unused']) == 1


def test_parallel_boss_entries_match_unavailable_egg_row_by_their_own_step(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4, 'リーキ': 4}
    foreign_entry = _boss_entry('アテナ', at=1000.0, step='A:1:boss-a')
    matched_entry = _boss_entry('リーキ', at=1100.0, step='A:1:boss-b')
    unavailable = {'decision': 'egg_row_unavailable', 'chart_step': 'A:1:boss-b',
                   'general': 'リーキ', 'at': 1150.0,
                   'observed_metric': {'castle': 'ボス', 'egg_row': 'unavailable'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [foreign_entry, matched_entry, unavailable], now=1151)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1751)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['general'] == 'アテナ'
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1851)
    assert len([r for r in audit.load_incidents(runtime_dir)
                if r.get('kind') == 'boss_entry_eggs_unused']) == 1


def _confirmed_card_boss_state(value, cards=('クースカン',)):
    value['policy']['world']['launched_orders']['A:1:boss'] = {
        'general': 'アテナ',
        'departure_binding': {'general': 'アテナ', 'cards': list(cards)}}
    return value


def test_boss_entry_with_confirmed_carried_card_and_no_use_is_recorded(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    event = records[0]['battle_event']
    assert event['resources'] == ['card']
    assert event['confirmed_cards'] == ['クースカン']
    assert event['cards_remaining'] == ['クースカン']
    title = audit._issue_title(records[0])
    assert 'ボス戦で切り札を使わず終了' in title
    assert '卵を使わず終了' not in title
    body = audit.render(records[0])
    assert 'ボス突入で切り札を使わず終了' in body
    assert '切り札の使用決定なしで' in body
    assert '卵使用の決定なしで' not in body
    comment = audit.render_comment(records[0])
    assert '切り札の使用決定なし' in comment
    assert '卵使用の決定なし' not in comment


def test_boss_entry_spent_confirmed_card_is_not_demanded(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10), cards=('クースカン', 'ノリウツール'))
    value['policy']['kit_spent'] = {'A:1:boss': ['クースカン', 'ノリウツール']}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_only_the_unspent_confirmed_card_is_demanded(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10), cards=('クースカン', 'ノリウツール'))
    value['policy']['kit_spent'] = {'A:1:boss': ['クースカン']}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['cards_remaining'] == ['ノリウツール']


def test_boss_entry_ignores_a_resource_use_from_another_step(runtime_dir):
    # docich#6381/#6370: boss_window中の ``monster_menu_choice`` は別stepの
    # 戦闘でも記録される。明示stepが違う決定で卵使用済みにしない。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    foreign_use = {'decision': 'monster_menu_choice', 'chart_step': 'A:1:other',
                   'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), foreign_use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1031 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['egg']


def test_boss_entry_accepts_a_resource_use_from_the_same_step(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    use = {'decision': 'monster_menu_choice', 'chart_step': 'A:1:boss',
           'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_card_use_matches_the_measured_general_over_a_stale_chain_step(runtime_dir):
    # docich#6994: a chained boss sortie can keep the launch/re-arm step on its
    # card flow. The measured battle actor is the identity that matters when
    # parallel boss windows overlap.
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    use = {'decision': 'battle_card_selected', 'chart_step': 'A:1:other',
           'general': 'アテナ', 'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_card_use_from_another_general_does_not_close_the_window(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    foreign_use = {'decision': 'battle_card_selected', 'chart_step': 'A:1:boss',
                   'general': 'リーキ', 'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), foreign_use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1031 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['card']


def test_boss_entry_card_use_accepts_the_top_level_ally_actor_shape(runtime_dir):
    # docich#7295: production battle rows can carry the measured actor as
    # ``ally`` rather than ``general``. That is still explicit actor evidence;
    # treating the row as anonymous wrongly leaves the boss-entry card window open.
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    use = {'decision': 'battle_card_selected', 'chart_step': 'A:1:other',
           'ally': 'アテナ', 'at': 1030.0, 'observed_metric': {}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_card_use_accepts_the_metric_ally_actor_shape(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    use = {'decision': 'battle_card_selected', 'chart_step': 'A:1:other',
           'at': 1030.0, 'observed_metric': {'ally': 'アテナ'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_confirmed_card_use_closes_the_card_window(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    use = {'decision': 'battle_card', 'at': 1030.0, 'observed_metric': {'card': 'クースカン'}}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ'), use], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_egg_use_does_not_close_a_confirmed_card_window(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    egg_use = {'decision': 'egg_choice_select', 'at': 1030.0, 'observed_metric': {}}
    egg_end = {'decision': 'battle_ally_egg_ended', 'at': 1040.0,
               'observed_metric': {'ally': 'アテナ'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), egg_use, egg_end], now=1041)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1041 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['card']



def test_boss_entry_card_is_not_due_before_the_allied_egg_stage_ends(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    egg_use = {'decision': 'monster_menu_choice', 'chart_step': 'A:1:boss',
               'at': 1030.0, 'observed_metric': {}}
    terminal = {'decision': 'battle_result', 'chart_step': 'A:1:boss', 'ally': 'アテナ',
                'castle': 'ボス', 'side': 'attack', 'outcome': 'unclassified', 'at': 1100.0,
                'observed_metric': {'egg_battle': True, 'egg_selected': 1,
                                    'egg_summon_seen': True, 'ally_hp': 49, 'enemy_hp': 15,
                                    'cards_left_unused': ['クースカン'], 'cards_used': [],
                                    'cards_selected': []}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), egg_use, terminal], now=1101)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_unused_egg_defers_the_card_until_the_egg_stage_resolves(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['egg']


def test_boss_entry_card_is_still_due_after_the_allied_egg_stage_ends(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    egg_use = {'decision': 'monster_menu_choice', 'chart_step': 'A:1:boss',
               'at': 1030.0, 'observed_metric': {}}
    egg_end = {'decision': 'battle_ally_egg_ended', 'at': 1090.0,
               'observed_metric': {'ally': 'アテナ'}}
    terminal = {'decision': 'battle_result', 'chart_step': 'A:1:boss', 'ally': 'アテナ',
                'castle': 'ボス', 'side': 'attack', 'outcome': 'unclassified', 'at': 1100.0,
                'observed_metric': {'egg_battle': True, 'egg_selected': 1,
                                    'egg_summon_seen': True, 'ally_hp': 49, 'enemy_hp': 15,
                                    'cards_left_unused': ['クースカン'], 'cards_used': [],
                                    'cards_selected': []}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), egg_use, egg_end, terminal], now=1101)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1101 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['card']


def test_boss_entry_terminal_unavailable_egg_leaves_the_card_due(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    terminal = {'decision': 'battle_result', 'chart_step': 'A:1:boss', 'ally': 'アテナ',
                'castle': 'ボス', 'side': 'attack', 'outcome': 'unclassified', 'at': 1100.0,
                'observed_metric': {'egg_battle': True, 'egg_summon_seen': True,
                                    'egg_menu_unavailable_seen': True,
                                    'cards_left_unused': ['クースカン'], 'cards_used': [],
                                    'cards_selected': []}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), terminal], now=1101)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1101 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['card']


def test_boss_entry_without_chart_step_does_not_infer_cards_from_other_sorties(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    entry = _boss_entry('アテナ')
    entry['chart_step'] = None
    audit.observe(runtime_dir, audit.capture(value), value, [entry], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    assert _boss_kinds(runtime_dir) == []


_A = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]


def _blind_state(kind, phase, tick=10):
    value = state(5, '3-4', tick)
    value['screen_kind'] = kind
    value['phase'] = phase
    return value


def _blind_kinds(runtime_dir):
    return [r['kind'] for r in audit.load_incidents(runtime_dir)
            if r.get('kind') == 'blind_a_streak']


def _press(runtime_dir, kind, phase, count, *, start=1000.0, actions=_A, step=2.0):
    for index in range(count):
        value = _blind_state(kind, phase, 10 + index)
        audit.observe(runtime_dir, audit.capture(value), value, [],
                      now=start + index * step, actions=actions)


def test_blind_a_streak_outside_dialogue_phases_is_recorded(runtime_dir):
    # g1373: unknown/text でAを送った約1,060件はほぼ全て会話・イベント系 phase。
    # それ以外の phase で盲目のAが続いたときだけ起票する。
    seen = []
    for index in range(audit.BLIND_A_THRESHOLD):
        value = _blind_state('unknown', 'field_menu', 10 + index)
        audit.observe(runtime_dir, audit.capture(value), value, [],
                      now=1000.0 + index * 2, actions=_A, on_sealed=seen.append)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'blind_a_streak']
    assert len(records) == 1 and len(seen) == 1
    record = records[0]
    assert record['auto_file'] is True
    event = record['battle_event']
    assert (event['phase'], event['screen_kind'], event['a_presses']) == (
        'field_menu', 'unknown', audit.BLIND_A_THRESHOLD)
    title = audit._issue_title(record)
    assert '読めない画面でAを連打' in title and 'field_menu' in title
    assert '画面の種類は未特定' in audit.render(record)


def test_blind_a_streak_ignores_dialogue_like_phases(runtime_dir):
    for phase in ('dialogue', 'event', 'concert', 'shop', 'month_menu', 'transition'):
        _press(runtime_dir, 'text', phase, audit.BLIND_A_THRESHOLD + 10)
    assert _blind_kinds(runtime_dir) == []


def test_blind_a_streak_battle_phase_uses_the_lower_threshold(runtime_dir):
    _press(runtime_dir, 'text', 'battle_intro', audit.BLIND_A_BATTLE_THRESHOLD - 1)
    assert _blind_kinds(runtime_dir) == []
    _press(runtime_dir, 'text', 'battle_intro', audit.BLIND_A_BATTLE_THRESHOLD)
    assert _blind_kinds(runtime_dir) == ['blind_a_streak']


def test_blind_a_streak_is_broken_by_a_readable_screen_or_other_buttons(runtime_dir):
    half = audit.BLIND_A_THRESHOLD - 1
    _press(runtime_dir, 'unknown', 'field_menu', half, start=1000.0)
    value = _blind_state('castle_menu', 'field_menu', 50)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1020.0, actions=_A)
    _press(runtime_dir, 'unknown', 'field_menu', half, start=1030.0)
    _press(runtime_dir, 'unknown', 'field_menu', 1, start=1050.0,
           actions=[{'type': 'pad', 'buttons': ['b'], 'hold_ms': 100}])
    _press(runtime_dir, 'unknown', 'field_menu', half, start=1060.0)
    assert _blind_kinds(runtime_dir) == []


def test_blind_a_streak_held_observations_keep_the_streak_but_do_not_count(runtime_dir):
    half = audit.BLIND_A_THRESHOLD - 1
    _press(runtime_dir, 'unknown', 'field_menu', half, start=1000.0)
    _press(runtime_dir, 'unknown', 'field_menu', 3, start=1012.0, actions=[])
    assert _blind_kinds(runtime_dir) == []
    _press(runtime_dir, 'unknown', 'field_menu', 1, start=1020.0)
    assert _blind_kinds(runtime_dir) == ['blind_a_streak']


def test_blind_a_streak_without_actions_is_not_evaluated_and_is_cooled_down(runtime_dir):
    _press(runtime_dir, 'unknown', 'field_menu', audit.BLIND_A_THRESHOLD + 5, actions=None)
    assert _blind_kinds(runtime_dir) == []
    _press(runtime_dir, 'unknown', 'field_menu', audit.BLIND_A_THRESHOLD, start=1000.0)
    _press(runtime_dir, 'unknown', 'field_menu', audit.BLIND_A_THRESHOLD, start=1200.0)
    assert _blind_kinds(runtime_dir) == ['blind_a_streak']


def test_blind_a_in_boss_window_counts_across_flipping_dialogue_phases(runtime_dir):
    # g1373 ブカティーニ: 卵4個でボス突入後、phase が dialogue / field / transition を
    # 行き来する text/unknown 画面へ A を52回。phase 単位の連続では積み上がらなかった。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    seen = []
    a = [{'type': 'pad', 'buttons': ['a']}]
    phases = ['dialogue', 'field', 'transition', 'dialogue']
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('ブカティーニ')],
                  now=1000, actions=a, on_sealed=seen.append)
    for i in range(1, audit.BLIND_A_BOSS_THRESHOLD - 1):
        value['phase'] = phases[i % len(phases)]
        value['screen_kind'] = 'text' if i % 3 else 'unknown'
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + i * 1.5,
                      actions=a if i % 7 else [], on_sealed=seen.append)
    assert _blind_kinds(runtime_dir) == []
    for i in range(audit.BLIND_A_BOSS_THRESHOLD, audit.BLIND_A_BOSS_THRESHOLD + 12):
        value['phase'] = phases[i % len(phases)]
        value['screen_kind'] = 'text'
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + i * 1.5,
                      actions=a, on_sealed=seen.append)
    records = [r for r in audit.load_incidents(runtime_dir) if r.get('kind') == 'blind_a_streak']
    assert len(records) == 1
    event = records[0]['battle_event']
    assert event['phase'] == audit.BLIND_A_BOSS_WINDOW
    assert event['a_presses'] >= audit.BLIND_A_BOSS_THRESHOLD


def test_blind_a_boss_window_resets_at_each_paced_summon_dialogue_press(runtime_dir):
    # docich#6401: summon_dialogue_paced is emitted once per battle, while the
    # owner intentionally sends later page-advance A presses. Each actual press
    # carries summon_dialogue_advanced, so those inputs are not blind.
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アルファルファ': 4}
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アルファルファ')],
                  now=1000, actions=_A)
    for i in range(1, audit.BLIND_A_BOSS_THRESHOLD + 4):
        rows = [{'decision': 'summon_dialogue_advanced', 'at': 1000 + i}] if i % 4 == 0 else []
        audit.observe(runtime_dir, audit.capture(value), value, rows,
                      now=1000 + i, actions=_A)
    assert _blind_kinds(runtime_dir) == []


def test_blind_a_boss_window_resets_at_season_king_dialogue_evidence(runtime_dir):
    # docich#6393: 四季王戦の台詞読取りを伴うAは戦闘テキスト送りの実証であり、
    # boss_window の未知画面への盲目A連打ではない。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アルファルファ': 4}
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アルファルファ')],
                  now=1000, actions=_A)
    for i in range(1, audit.BLIND_A_BOSS_THRESHOLD + 4):
        rows = [{'decision': 'season_king_battle_text', 'at': 1000 + i}] if i % 3 == 0 else []
        audit.observe(runtime_dir, audit.capture(value), value, rows,
                      now=1000 + i, actions=_A)
    assert _blind_kinds(runtime_dir) == []


def test_blind_a_boss_window_ends_when_an_egg_decision_closes_it(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    a = [{'type': 'pad', 'buttons': ['a']}]
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('ブカティーニ')],
                  now=1000, actions=a)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': sorted(audit.BOSS_ENTRY_EGG_USE_DECISIONS)[0], 'at': 1001}],
                  now=1001, actions=a)
    for i in range(2, audit.BLIND_A_BOSS_THRESHOLD + 6):
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + i, actions=a)
    assert _blind_kinds(runtime_dir) == []


def _boss_terminal_result(general, *, at=1040.0, step='A:1:boss', outcome='win'):
    return {'decision': 'battle_result', 'ally': general, 'enemy': 'プリンス',
            'chart_step': step, 'at': at, 'outcome': outcome,
            'observed_metric': {'ally_hp': 0 if outcome == 'loss' else 12,
                                'enemy_hp': 100 if outcome == 'loss' else 0},
            'reason': '戦闘終了時のHP表示から判定'}


def test_blind_a_boss_window_ends_at_the_matching_terminal_battle_result(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'チコリ': 4}
    a = [{'type': 'pad', 'buttons': ['a']}]
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('チコリ')],
                  now=1000, actions=a)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_terminal_result('チコリ')], now=1041, actions=a)
    value['phase'] = 'concert'
    for i in range(2, audit.BLIND_A_BOSS_THRESHOLD + 6):
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1040 + i, actions=a)
    assert _blind_kinds(runtime_dir) == []
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_terminal_result_does_not_hide_the_unused_resource_window(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'チコリ': 4}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('チコリ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_terminal_result('チコリ', outcome='loss')], now=1041)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['general'] == 'チコリ'


def test_blind_a_boss_window_survives_an_unmatched_terminal_battle_result(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'チコリ': 4}
    a = [{'type': 'pad', 'buttons': ['a']}]
    value['screen_kind'] = 'text'
    value['phase'] = 'dialogue'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('チコリ')],
                  now=1000, actions=a)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_terminal_result('チコリ', step='A:1:other')], now=1041, actions=a)
    value['phase'] = 'concert'
    for i in range(2, audit.BLIND_A_BOSS_THRESHOLD + 2):
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1040 + i, actions=a)
    assert _blind_kinds(runtime_dir) == ['blind_a_streak']


class _DiagFrame:
    def __init__(self, tag=b'x'):
        self.tag = tag

    def png_bytes(self):
        return b'\x89PNG-' + self.tag


def _diag_names(runtime_dir):
    directory = runtime_dir / audit.DIAG_FRAME_DIR
    return sorted(p.name for p in directory.iterdir()) if directory.is_dir() else []


def test_diag_frames_are_kept_only_for_unreadable_screens_in_a_boss_window(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    value['screen_kind'] = 'text'
    # no boss window and no A streak yet (a held observation): nothing is kept
    audit.observe(runtime_dir, audit.capture(value), value, [], now=900,
                  actions=[], frame=_DiagFrame())
    assert _diag_names(runtime_dir) == []
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('ブカティーニ')],
                  now=1000, actions=[{'type': 'pad', 'buttons': ['a']}], frame=_DiagFrame())
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1001.5, actions=[],
                  frame=_DiagFrame(b'y'))
    value['screen_kind'] = 'egg_battle_menu'      # readable: the bot already keeps it
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1003,
                  actions=[{'type': 'pad', 'buttons': ['a']}], frame=_DiagFrame())
    assert _diag_names(runtime_dir) == [f'{1000000:013d}-text-a.png',
                                        f'{1001500:013d}-text-hold.png']


def test_diag_frames_are_bounded(runtime_dir, monkeypatch):
    monkeypatch.setattr(audit, 'DIAG_FRAME_KEEP', 5)
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    value['screen_kind'] = 'unknown'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')],
                  now=1000, actions=[], frame=_DiagFrame())
    for i in range(1, 12):
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + i,
                      actions=[], frame=_DiagFrame())
    assert len(_diag_names(runtime_dir)) == 5


def test_diag_preserve_without_since_keeps_the_newest_frames(tmp_path):
    # docich#6008: records carry no `at`/`entered_at`, so `since` is usually
    # None and the preserve must fall back to the newest frames, not the oldest.
    directory = tmp_path / audit.DIAG_FRAME_DIR
    directory.mkdir(parents=True)
    for i in range(5):
        (directory / f'{1796000000000 + i * 1000:013d}-text-a.png').write_bytes(b'x')
    diag = audit._preserve_diag_frames(tmp_path, 'inc-6008', limit=2)
    assert diag['count'] == 2
    assert diag['first'] == f'{1796000003000:013d}-text-a.png'
    assert diag['last'] == f'{1796000004000:013d}-text-a.png'


def test_diag_preserve_with_since_filters_then_keeps_the_newest(tmp_path):
    directory = tmp_path / audit.DIAG_FRAME_DIR
    directory.mkdir(parents=True)
    for i in range(5):
        (directory / f'{1796000000000 + i * 1000:013d}-text-a.png').write_bytes(b'x')
    diag = audit._preserve_diag_frames(tmp_path, 'inc-6008',
                                       since=1796000003.0, limit=2)
    assert diag['count'] == 2
    assert diag['first'] == f'{1796000003000:013d}-text-a.png'
    assert diag['last'] == f'{1796000004000:013d}-text-a.png'


def test_boss_entry_incident_preserves_the_fight_frames_and_says_where(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'ブカティーニ': 4}
    value['screen_kind'] = 'text'
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('ブカティーニ')],
                  now=1000, actions=[{'type': 'pad', 'buttons': ['a']}], frame=_DiagFrame())
    for i in range(1, 4):
        audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + i * 2,
                      actions=[{'type': 'pad', 'buttons': ['a']}], frame=_DiagFrame())
    value['policy']['tick'] = 20
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1, actions=[])
    record = [r for r in audit.load_incidents(runtime_dir)
              if r.get('kind') == 'boss_entry_eggs_unused'][0]
    diag = record['evidence']['diag_frames']
    assert diag['count'] == 4 and diag['dir'].startswith(audit.DIAG_PRESERVE_DIR + '/')
    saved = sorted(p.name for p in (runtime_dir / diag['dir']).iterdir())
    assert len(saved) == 4 and saved[0] == diag['first']
    body = audit.render(record)
    assert diag['dir'] in body and '診断フレーム' in body


def test_incident_without_kept_frames_says_so(runtime_dir):
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    value['policy']['tick'] = 20
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 1)
    record = [r for r in audit.load_incidents(runtime_dir)
              if r.get('kind') == 'boss_entry_eggs_unused'][0]
    assert record['evidence']['diag_frames'] is None
    assert '保存なし' in audit.render(record)


def _camp_state(month, start, tick, *, general='カシュー', first_tick=None,
                chapter=10, flow=None):
    value = state(chapter, month, tick, flow=flow)
    mem = value['policy']
    mem['month_start_tick'] = start
    mem['month_durations'] = [100, 100, 100]
    mem['general_statuses'] = {
        'complete': True,
        'statuses': {general: {
            'location': 'camp', 'location_observed': True,
            'hp': 10, 'max_hp': 10, 'status_text': 'キャンプしています',
            'camp_observed': True, 'broken': False, 'tick': tick,
        }},
    }
    mem['camp_status_seen'] = {
        'scope': {'chapter': chapter},
        'actors': {general: {'tick': start if first_tick is None else first_tick}},
    }
    return value


def test_camp_age_counts_month_boundaries():
    value = _camp_state('1-1', 1000, 1100, first_tick=850)
    assert audit._camp_age_months(value['policy'], 'カシュー') == 3
    value = _camp_state('1-1', 1000, 1100, first_tick=950)
    assert audit._camp_age_months(value['policy'], 'カシュー') == 2


def test_camp_abandon_is_recorded_and_titled(runtime_dir):
    value = _camp_state('1-1', 1000, 1100, first_tick=850)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100,
                  on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'camp_abandoned'
    assert record['camp_stay']['months'] == 3
    assert record['auto_file'] is True
    assert '野営放置' in audit._issue_title(record)
    assert '### 野営放置' in audit.render(record)
    assert len(seen) == 1


def test_camp_abandon_carries_the_recall_attempt_evidence(runtime_dir):
    value = _camp_state('1-1', 1000, 1100, first_tick=850)
    note(runtime_dir, 1095, 'retreat_recheck_unconfirmed', general='カシュー',
         reason='一覧の走査が遮られたため入力せず退避', resulting_event='needs_observation')
    note(runtime_dir, 1098, 'camp_status_recall_pending', general='カシュー',
         reason='本人ステータスの在営を確認',
         resulting_event='camp_observed_position_unconfirmed')
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    attempts = record['recall_attempts']
    assert [a['decision'] for a in attempts] == [
        'retreat_recheck_unconfirmed', 'camp_status_recall_pending']
    rendered = audit.render(record)
    assert '帰還の試行' in rendered
    assert 'retreat_recheck_unconfirmed' in rendered
    assert '一覧の走査が遮られた' in rendered


def test_camp_recall_evidence_excludes_other_generals_and_old_rows(runtime_dir):
    value = _camp_state('1-1', 3000, 4000, first_tick=850)
    note(runtime_dir, 3950, 'retreat_recheck_unconfirmed', general='ナストリーニ',
         reason='別将軍の失敗理由', resulting_event='needs_observation')
    note(runtime_dir, 100, 'camp_status_recall_pending', general='カシュー',
         reason='30分窓より古い試行', resulting_event='camp_observed_position_unconfirmed')
    audit.observe(runtime_dir, audit.capture(value), value, [], now=4000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['recall_attempts'] == []
    assert '記録なし' in audit.render(record)


def test_camp_must_stay_three_consecutive_months(runtime_dir):
    first = _camp_state('1-1', 1000, 1100, first_tick=1000)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1100)
    assert audit.load_incidents(runtime_dir) == []
    second = _camp_state('1-2', 1100, 1200, first_tick=1000)
    audit.observe(runtime_dir, audit.capture(second), second, [], now=1200)
    assert audit.load_incidents(runtime_dir) == []
    third = _camp_state('1-3', 1200, 1300, first_tick=1000)
    audit.observe(runtime_dir, audit.capture(third), third, [], now=1300)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['camp_stay']['months'] == 3


def test_camp_return_resets_the_stay(runtime_dir):
    third = _camp_state('1-3', 1200, 1300, first_tick=1000)
    audit.observe(runtime_dir, audit.capture(third), third, [], now=1300)
    assert len(audit.load_incidents(runtime_dir)) == 1
    returned = _camp_state('1-3', 1200, 1300, first_tick=1000)
    returned['policy']['general_statuses'] = {'complete': True, 'statuses': {}}
    audit.observe(runtime_dir, audit.capture(returned), returned, [], now=1310)
    # A stale camp_status_seen tick must not resurrect the old stay.
    again = _camp_state('1-3', 1200, 1310, first_tick=1000)
    audit.observe(runtime_dir, audit.capture(again), again, [], now=1320)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_camp_abandon_waits_for_a_dispatched_recall(runtime_dir):
    flow = {'recall_verification': {
        'general': 'カシュー', 'status': 'dispatched', 'input_sent': True,
        'chapter': 11, 'identity': dict(IDENTITY),
    }}
    value = _camp_state('1-1', 1000, 1100, first_tick=850,
                        chapter=11, flow=flow)
    value['policy']['_run_identity'] = dict(IDENTITY)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    assert audit.load_incidents(runtime_dir) == []


def test_camp_abandon_still_reports_an_unconfirmed_recall(runtime_dir):
    flow = {'recall_verification': {
        'general': 'カシュー', 'status': 'arrival_unconfirmed',
        'input_sent': True, 'chapter': 11, 'identity': dict(IDENTITY),
    }}
    value = _camp_state('1-1', 1000, 1100, first_tick=850,
                        chapter=11, flow=flow)
    value['policy']['_run_identity'] = dict(IDENTITY)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'camp_abandoned'


def test_camp_abandon_rejects_a_recall_from_another_run(runtime_dir):
    other = dict(IDENTITY, runtime_id='g2-other')
    flow = {'recall_verification': {
        'general': 'カシュー', 'status': 'dispatched', 'input_sent': True,
        'chapter': 11, 'identity': other,
    }}
    value = _camp_state('1-1', 1000, 1100, first_tick=850,
                        chapter=11, flow=flow)
    value['policy']['_run_identity'] = dict(IDENTITY)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'camp_abandoned'


def test_camp_abandon_rejects_a_dispatched_recall_without_a_send_receipt(runtime_dir):
    flow = {'recall_verification': {
        'general': 'カシュー', 'status': 'dispatched', 'input_sent': False,
        'chapter': 11, 'identity': dict(IDENTITY),
    }}
    value = _camp_state('1-1', 1000, 1100, first_tick=850,
                        chapter=11, flow=flow)
    value['policy']['_run_identity'] = dict(IDENTITY)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'camp_abandoned'


def _boss_camp_state(exempt_months):
    value = _camp_state('1-1', 1000, 1100, first_tick=850, chapter=11)
    mem = value['policy']
    boss = chart.boss_castle(11)
    normal = [name for name in chart.CASTLE_NAMES[11]
              if name not in {chart.home_castle(11), boss}]
    mem['captured'] = normal
    mem['general_statuses']['statuses']['カシュー']['marker'] = {
        'castle_candidate': boss,
    }
    mem['boss_camp_exempt'] = {'カシュー': exempt_months}
    return value


@pytest.mark.parametrize('exempt_months', [1, 3])
def test_camp_abandon_ignores_a_boss_camp_inside_the_exemption(runtime_dir, exempt_months):
    value = _boss_camp_state(exempt_months)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    assert audit.load_incidents(runtime_dir) == []


def test_camp_abandon_reports_a_boss_camp_after_the_exemption(runtime_dir):
    value = _boss_camp_state(4)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'camp_abandoned'


def _ch10_relay_camp_state(exempt_months, *, boss_bound=False):
    value = _camp_state('1-1', 1000, 1100, first_tick=850, chapter=10)
    mem = value['policy']
    row = mem['general_statuses']['statuses']['カシュー']
    row['marker'] = ({'castle_candidate': chart.boss_castle(10)} if boss_bound
                     else {'marker_field': list(chart.CH10_WALL_SE)})
    mem['boss_camp_exempt'] = {'カシュー': exempt_months}
    return value


@pytest.mark.parametrize('boss_bound', [False, True])
@pytest.mark.parametrize('exempt_months', [3, 4, 5])
def test_camp_abandon_ignores_a_ch10_relay_camp_inside_the_extended_exemption(
        runtime_dir, exempt_months, boss_bound):
    value = _ch10_relay_camp_state(exempt_months, boss_bound=boss_bound)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    assert audit.load_incidents(runtime_dir) == []


@pytest.mark.parametrize('boss_bound', [False, True])
def test_camp_abandon_reports_a_ch10_relay_camp_after_the_extended_exemption(
        runtime_dir, boss_bound):
    value = _ch10_relay_camp_state(6, boss_bound=boss_bound)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'camp_abandoned'


def _chikujou_state(month='1-1', gold=1000, *, staffed=True, candidates=True):
    value = state(10, month, 0)
    mem = value['policy']
    home = chart.home_castle(10)
    other = next(c for c in chart.CASTLE_NAMES[10] if c != home)
    mem['captured'] = [other] if candidates else []
    mem['world']['garrison'] = ({home: ['A'], other: ['B']} if staffed else {})
    mem['general_statuses'] = {
        'complete': True,
        'statuses': ({home: {'location': 'castle', 'castle': home},
                      other: {'location': 'castle', 'castle': other}}
                     if staffed else {}),
    }
    mem['shop'] = {
        'key': month, 'chikujou': 'skipped', 'gold_start': gold,
        'hero_repair_reserve': 0, 'egg': 'done', 'soldiers_done': True,
        'soldiers': 0, 'recruit': 'done', 'recruit_reserve': 0,
        'merchant_done': True, 'items': [],
    }
    value['gold'] = gold
    return value


def test_chikujou_month_end_with_resources_is_recorded(runtime_dir):
    value = _chikujou_state()
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['chikujou_event']['gold'] == 1000
    assert record['chikujou_event']['staffed_candidates']
    assert '築城可能なまま月一終了' in audit._issue_title(record)
    assert '### 築城' in audit.render(record)
    assert len(seen) == 1


def test_bare_month_confirm_is_not_a_month_end(runtime_dir):
    # docich#6242: ch9 30-6 — a recruit fee confirm recorded as month_confirm
    # while the month kept running must not file chikujou_available_at_end.
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_confirm', 'month': '1-1',
                    'choice': 'うむッ!', 'reason': '月初メニュー終了の確認',
                    'at': 1000}],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_month_yes_no_confirm_is_never_a_month_end(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_yes_no_confirm', 'month': '1-1',
                    'choice': 'うむッ!', 'at': 1000,
                    'observed_metric': {'exit_armed': False,
                                        'merchant_confirm_armed': False}}],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_armed_exit_month_confirm_still_files_the_month_end(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_confirm', 'month': '1-1',
                    'choice': 'うむッ!', 'reason': '月初メニュー終了の確認',
                    'at': 1000,
                    'observed_metric': {'exit_armed': True}}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_available_at_end'
    assert records[0]['chikujou_event']['outcome'] == 'ended'


def test_month_confirm_corroborated_by_month_done_files_the_month_end(runtime_dir):
    # A legacy month_confirm without the exit_armed metric still counts when
    # the same month's month_done is in the evidence history (the confirm
    # lands in a later observe() batch than the close itself).
    value = _chikujou_state()
    note(runtime_dir, 999, decision='month_done', month='1-1',
         reason='月一の購入を終了')
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_confirm', 'month': '1-1',
                    'choice': 'うむッ!', 'reason': '月初メニュー終了の確認',
                    'at': 1000}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_same_month_maxed_evidence_survives_the_history_filter(runtime_dir):
    value = _chikujou_state()
    mem = value['policy']
    home = chart.home_castle(10)
    other = mem['captured'][0]
    third = next(c for c in chart.CASTLE_NAMES[10] if c not in (home, other))
    mem['captured'].append(third)
    mem['world']['garrison'][third] = ['C']
    mem['general_statuses']['statuses'][third] = {'location': 'castle', 'castle': third}
    note(runtime_dir, 999, decision='chikujou_max_level_seen', month='1-1',
         observed_metric={'castles': [other], 'level': 5},
         reason='実一覧でレベル5を確認した城は当月の選択を省く')
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    event = record['chikujou_event']
    assert event['maxed'] == [other]
    assert other not in event['candidates']
    assert third in event['staffed_candidates']


def test_chikujou_month_end_renders_last_held_visible_rows(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 998, decision='chikujou_scroll', month='1-1',
         observed_metric={'action': 'down', 'direction': 'down', 'mode': 'scan',
                          'visible': ['アトランチス', 'ファルゲ', 'リグア', 'アルマムーン'],
                          'seen': ['アルマムーン'], 'missing': ['リグア'],
                          'unseen': ['いちじょうだに'], 'scrolls': 8},
         reason='築城一覧を下へ進める')
    note(runtime_dir, 999, decision='chikujou_held', month='1-1',
         deviation_reason='castle_scan_exhausted',
         observed_metric={'visible': ['アトランチス', 'ファルゲ', 'リグア', 'アルマムーン'],
                          'seen': ['アルマムーン', 'ファルゲ'],
                          'missing': ['リグア', 'いちじょうだに'],
                          'unseen': ['いちじょうだに'],
                          'selected': 'アルマムーン', 'direction': 'down', 'mode': 'scan',
                          'scrolls': 9, 'stalled': 3},
         reason='築城一覧を往復しても候補行を確認できないためBで戻る')
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_scan_exhausted']
    assert record['chikujou_scan_exhausted'] is True
    diagnostic = record['chikujou_event']['terminal_diagnostic']
    assert diagnostic['deviation_reason'] == 'castle_scan_exhausted'
    assert diagnostic['visible'] == ['アトランチス', 'ファルゲ', 'リグア', 'アルマムーン']
    assert diagnostic['seen'] == ['アルマムーン', 'ファルゲ']
    assert diagnostic['missing'] == ['リグア', 'いちじょうだに']
    assert diagnostic['unseen'] == ['いちじょうだに']
    assert diagnostic['selected'] == 'アルマムーン'
    assert diagnostic['direction'] == 'down'
    assert diagnostic['mode'] == 'scan'
    assert diagnostic['scrolls'] == 9
    assert diagnostic['stalled'] == 3
    assert diagnostic['scroll_trace'][-1]['action'] == 'down'
    assert diagnostic['scroll_trace'][-1]['visible'] == ['アトランチス', 'ファルゲ', 'リグア', 'アルマムーン']
    rendered = audit.render(record)
    assert '最終保留理由: castle_scan_exhausted' in rendered
    assert 'ファルゲ' in rendered
    assert 'scrolls: 9 / stalled: 3' in rendered
    assert '一覧未出現: いちじょうだに' in rendered
    assert 'scroll: action=down' in rendered


def _chikujou_held_note(runtime, at, deviation_reason, **metric):
    note(runtime, at, decision='chikujou_held', month='1-1',
         deviation_reason=deviation_reason,
         observed_metric=metric,
         reason='築城の画面遷移を有限回待っても確認できないため、追加確定せずBで戻る')


def _observe_chikujou_month_end(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    return records[0]


def test_chikujou_diagnostic_survives_list_fields_that_are_not_lists():
    # ``seen`` / ``missing`` were read twice and the second, unchecked read won:
    # a count instead of a list raised TypeError and lost the whole audit.
    diagnostic = audit._chikujou_terminal_diagnostic(
        [{'decision': 'chikujou_held', 'month': '1-1',
          'deviation_reason': 'castle_scan_exhausted',
          'observed_metric': {'seen': 3, 'missing': True, 'direction': 'down', 'mode': 'scan'}}],
        '1-1')
    # Empty fields are left out of the published diagnostic.
    assert 'seen' not in diagnostic
    assert 'missing' not in diagnostic
    assert diagnostic['direction'] == 'down'
    assert diagnostic['mode'] == 'scan'


def test_chikujou_month_end_held_on_unread_list_is_medium_confidence(runtime_dir):
    # docich#6049: ch8 25-10 (occurrence deb055146ca2a28e1d57) ended on
    # castle_list_unread — the build list never satisfied the four-row
    # structure, so no candidate row was ever confirmed. That is the same
    # fail-closed class as castle_scan_exhausted (#5993), not a proven
    # missed build, and must not file at high confidence.
    _chikujou_held_note(runtime_dir, 999, 'castle_list_unread',
                        castle='しらかわ',
                        text='つき8464Gあるまむーん5おかざき5ながはま5',
                        screen_kind='menu')
    record = _observe_chikujou_month_end(runtime_dir)
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_castle_list_unread']
    assert record['chikujou_unverified_hold'] == 'castle_list_unread'
    assert record['chikujou_scan_exhausted'] is False
    diagnostic = record['chikujou_event']['terminal_diagnostic']
    assert diagnostic['deviation_reason'] == 'castle_list_unread'
    assert diagnostic['castle'] == 'しらかわ'


@pytest.mark.parametrize('reason', [
    'list_payment_unconfirmed',
    'result_frame_unchanged',
    'result_castle_unconfirmed',
    'confirmation_result_unconfirmed',
    'quote_castle_unconfirmed',
    'quote_cursor_unread',
    'refusal_frame_unchanged',
    'castle_selection_unconfirmed',
    'build_screen_unclassified',
])
def test_chikujou_month_end_on_other_unverified_waits_is_medium(runtime_dir, reason):
    # docich#6049: every _chikujou_wait terminal reason is a bounded
    # fail-closed hold that never confirmed the castle row or the payment.
    _chikujou_held_note(runtime_dir, 999, reason, castle='しらかわ')
    record = _observe_chikujou_month_end(runtime_dir)
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == [f'chikujou_{reason}']
    assert record['chikujou_unverified_hold'] == reason


def test_chikujou_month_end_without_hold_stays_high_confidence(runtime_dir):
    # docich#6049: a month that ended with a buildable castle and no
    # fail-closed hold is still a proven missed build at high confidence.
    record = _observe_chikujou_month_end(runtime_dir)
    assert record['confidence'] == 'high'
    assert record['confidence_reasons'] == []
    assert record['chikujou_unverified_hold'] is None


def test_chikujou_month_end_uses_live_policy_gold_over_stale_outer_gold(runtime_dir):
    # docich#5465: the last verified upgrade left 30G (the 30G reserve),
    # while the outer state still carried the pre-payment 35G observation.
    # The audit must not report another affordable build from that stale copy.
    value = _chikujou_state(gold=35)
    mem = value['policy']
    home = chart.home_castle(10)
    mem['gold'] = 30
    mem['shop']['chikujou_tried'] = [home]
    mem['shop']['chikujou_upgrades'] = [
        {'castle': home, 'cost': 5, 'gold_before': 35, 'gold_after': 30},
    ]

    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)

    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_month_end_uses_policy_gold_over_stale_transaction_metric(runtime_dir):
    # A gold_after value belongs to its transaction and can be older than the
    # current policy header after a later purchase.
    value = _chikujou_state(gold=35)
    mem = value['policy']
    home = chart.home_castle(10)
    mem['gold'] = 30
    mem['shop']['chikujou_tried'] = [home]
    mem['shop']['chikujou_upgrades'] = [
        {'castle': home, 'cost': 5, 'gold_before': 35, 'gold_after': 30},
    ]

    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'observed_metric': {'gold_after': 35},
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)

    assert audit.load_incidents(runtime_dir) == []

def test_chikujou_incident_names_the_refusal_window_it_skipped_in(runtime_dir):
    # docich#5151: 月を閉じた理由が「拒否スキップ枠」なのか別経路なのかを
    # issue 本文だけで判別できるよう、拒否の skips と対象城を記録に残す。
    value = _chikujou_state()
    home = chart.home_castle(10)
    value['policy']['chikujou_refused'] = {'castles': [home], 'skips': 1}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['chikujou_refused_skips'] == 1
    assert record['chikujou_refused_castles'] == [home]


def test_chikujou_month_end_held_for_unresolved_egg_is_not_high_confidence(runtime_dir):
    """docich#5094 / #5045: a fail-closed hold is not a silent loss.

    The month ended with a buildable castle list only because the egg
    recovery payment was unverified, so the card/castle rows stayed held.
    The audit keeps the occurrence countable, but must not file it as a
    high-confidence missed build (the filer defaults to min_confidence=high).
    """
    value = _chikujou_state()
    value['policy']['shop'].update({'cards_held': 'recruit_pending',
                                    'chikujou_held': True,
                                    'recruit': 'deferred_egg',
                                    'egg': 'unverified'})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_cards_held_for_recruit', 'month': '1-1', 'at': 999},
                   {'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_held_for_egg_unverified']
    assert record['chikujou_event']['held_for'] == 'egg_unverified'
    assert record['chikujou_held_for'] == 'egg_unverified'
    assert '保留' in audit.render(record)


def test_chikujou_month_end_held_for_unresolved_recruit_names_the_recruit(runtime_dir):
    value = _chikujou_state()
    value['policy']['shop'].update({'cards_held': 'recruit_pending',
                                    'chikujou_held': True,
                                    'recruit': 'pending', 'egg': 'done'})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_held_for_recruit_pending']


def test_chikujou_month_end_after_released_hold_stays_high_confidence(runtime_dir):
    value = _chikujou_state()
    value['policy']['shop'].update({'chikujou': 'check', 'recruit': 'pending',
                                    'egg': 'done'})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['chikujou_event']['held_for'] is None


def test_chikujou_month_end_after_reserve_skip_is_not_high_confidence(runtime_dir):
    """docich#5186: the flow's reserve math held the build money all month.

    The eval marker (`chikujou_last_eval` with affordable=False) is the
    recorded reason the month ended unbuilt, so the audit keeps the
    occurrence countable but must not file it as a high-confidence missed
    build (the filer defaults to min_confidence=high).
    """
    value = _chikujou_state()
    value['policy']['shop']['chikujou'] = 'check'
    value['policy']['shop']['chikujou_last_eval'] = {'month': '1-1', 'gold': 216,
                                                    'reserve': 250,
                                                    'affordable': False}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_reserve_skipped']
    assert record['chikujou_reserve_skipped'] is True
    assert record['chikujou_event']['reserve_skipped'] is True


def test_chikujou_stale_reserve_skip_marker_still_files(runtime_dir):
    """A marker from an earlier month must not cover this month's end."""
    value = _chikujou_state()
    value['policy']['shop']['chikujou_last_eval'] = {'month': '0-12', 'gold': 10,
                                                    'reserve': 500,
                                                    'affordable': False}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['chikujou_reserve_skipped'] is False
    assert record['chikujou_event']['reserve_skipped'] is False


def test_chikujou_month_end_without_resources_is_not_recorded(runtime_dir):
    value = _chikujou_state(gold=0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_month_end_without_staff_is_not_recorded(runtime_dir):
    value = _chikujou_state(staffed=False)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_per_castle_decline_does_not_end_the_month(runtime_dir):
    value = _chikujou_state()
    value['policy']['shop']['chikujou'] = 'check'
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined',
                    'reason': '築城の実費が不明か必要資金を割るため、支払わず見送る',
                    'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_terminal_decline_with_resources_is_recorded(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined',
                    'reason': '当月未試行で増築候補となる所有城がなくなったため、築城を終える',
                    'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_cancelled_with_resources'
    assert '築城可能なのにキャンセル' in audit._issue_title(records[0])


def test_chikujou_terminal_decline_reads_live_sub_rows_tried(runtime_dir):
    """The shop ledger only merges a chikujou sub's tried rows when the sub
    finishes, so a live sub's refusals used to be counted as still-available
    candidates (docich#5026)."""
    value = _chikujou_state()
    mem = value['policy']
    home = chart.home_castle(10)
    other = next(c for c in chart.CASTLE_NAMES[10] if c != home)
    mem['shop']['chikujou'] = 'check'
    _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '1-1',
                        'rows_tried': [home, other], 'presses': 4}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined',
                    'reason': '当月未試行で増築候補となる所有城がなくなったため、築城を終える',
                    'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_terminal_decline_still_reports_untried_candidate(runtime_dir):
    value = _chikujou_state()
    mem = value['policy']
    home = chart.home_castle(10)
    mem['shop']['chikujou'] = 'check'
    _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '1-1',
                        'rows_tried': [home], 'presses': 2}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined',
                    'reason': '当月未試行で増築候補となる所有城がなくなったため、築城を終える',
                    'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_cancelled_with_resources'


def test_chikujou_terminal_decline_ignores_other_month_sub(runtime_dir):
    value = _chikujou_state()
    mem = value['policy']
    _flow(mem)['month_sub'] = {'kind': 'chikujou', 'key': '1-0',
                        'rows_tried': [chart.home_castle(10)]}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined',
                    'reason': '当月未試行で増築候補となる所有城がなくなったため、築城を終える',
                    'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_cancelled_with_resources'


def test_chikujou_leftover_after_dispatch_yield_is_not_high_confidence(runtime_dir):
    """docich#6240: the boss-dispatch yield popped the sub and re-queued the
    unpaid slot to 'check'; the orphaned castle list the leftover handler
    then closes is the designed deferral, not a proven missed build."""
    value = _chikujou_state()
    value['policy']['shop']['chikujou'] = 'check'
    value['policy']['shop']['chikujou_yielded'] = True
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_leftover', 'month': '1-1',
                    'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_cancelled_with_resources'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_yielded_to_dispatch']
    assert record['chikujou_yielded_to_dispatch'] is True
    assert record['chikujou_event']['yielded_to_dispatch'] is True


def test_chikujou_leftover_without_yield_stays_high_confidence(runtime_dir):
    """A leftover close with no dispatch yield is still a real cancelled
    build: the medium downgrade must not mask genuine missed builds."""
    value = _chikujou_state()
    value['policy']['shop']['chikujou'] = 'check'
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_leftover', 'month': '1-1',
                    'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_cancelled_with_resources'
    assert records[0]['confidence'] == 'high'
    assert records[0]['chikujou_yielded_to_dispatch'] is False


def test_chikujou_month_end_after_dispatch_yield_is_not_high_confidence(runtime_dir):
    """docich#6240: dispatch stayed starved so the re-queued 'check' never
    reopened; the month end is the same designed deferral."""
    value = _chikujou_state()
    value['policy']['shop']['chikujou'] = 'check'
    value['policy']['shop']['chikujou_yielded'] = True
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_yielded_to_dispatch']
    assert record['chikujou_event']['yielded_to_dispatch'] is True


def _chikujou_candidates(mem):
    from docich.hanjuku.strategy import economy
    return sorted(economy._chikujou_candidates(mem))


def test_chikujou_skip_after_matching_refusal_is_not_recorded(runtime_dir):
    """month.py defers 築城 for up to two months after it read a refusal from
    the native list with the same castle set, so that skipped month is not a
    missed build (docich#5061)."""
    value = _chikujou_state()
    mem = value['policy']
    mem['chikujou_refused'] = {'castles': _chikujou_candidates(mem), 'skips': 1}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_skip_after_refusal_rearms_when_a_castle_is_added(runtime_dir):
    """A changed castle set no longer matches the refused set, so the month end
    is a real missed build again."""
    value = _chikujou_state()
    mem = value['policy']
    mem['chikujou_refused'] = {'castles': _chikujou_candidates(mem), 'skips': 1}
    home = chart.home_castle(10)
    extra = next(c for c in chart.CASTLE_NAMES[10]
                 if c != home and c not in mem['captured'])
    mem['captured'] = [*mem['captured'], extra]
    mem['world']['garrison'][extra] = ['C']
    mem['general_statuses']['statuses'][extra] = {'location': 'castle', 'castle': extra}
    assert _chikujou_candidates(mem) != mem['chikujou_refused']['castles']
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_month_end_after_cost_decline_is_not_recorded(runtime_dir):
    """docich#5081: the native quote the bot declined is not visible to the
    gold>=reserve+spare heuristic, so that month end is not a missed build."""
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined', 'month': '1-1', 'at': 999,
                    'reason': '築城の実費が不明か必要資金を割るため、支払わず見送る',
                    'observed_metric': {'cost': None, 'gold': 32, 'reserve': 30}},
                   {'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_decline_followed_by_a_later_quote_still_records(runtime_dir):
    """A reopened 築城 sub after the decline can still be a real missed build."""
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined', 'month': '1-1', 'at': 990,
                    'reason': '築城の実費が不明か必要資金を割るため、支払わず見送る'},
                   {'decision': 'chikujou_confirm', 'month': '1-1', 'at': 995},
                   {'decision': 'month_done', 'month': '1-1', 'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_cost_decline_from_another_month_still_records(runtime_dir):
    """The 120 s decision window spans month boundaries; only this month's
    decline may suppress the alert."""
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined', 'month': '1-0', 'at': 999,
                    'reason': '築城の実費が不明か必要資金を割るため、支払わず見送る'},
                   {'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_terminal_decline_is_not_a_cost_decline(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_declined', 'month': '1-1', 'at': 999,
                    'reason': '当月未試行で増築候補となる所有城がなくなったため、築城を終える'},
                   {'decision': 'month_done', 'month': '1-1', 'at': 1000}], now=1000)
    assert audit.load_incidents(runtime_dir)[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_month_end_with_unreadable_menu_row_is_medium_confidence(runtime_dir):
    """docich#5097 / #5079: a bounded wait that still could not read ちくじょう
    is a named, medium-confidence occurrence rather than a reason-less alarm."""
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_menu_unreadable', 'month': '1-1', 'at': 999,
                    'observed_metric': {'skipped': True, 'waits': 4},
                    'reason': '有限回待ってもちくじょう行を読めないため、当月は築城せずに月を終える'},
                   {'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'chikujou_available_at_end'
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_menu_unreadable']
    assert record['chikujou_menu_unreadable'] is True
    assert '築城行の読取り: 不可' in audit.render(record)

def test_chikujou_month_end_after_unread_affordability_is_medium_confidence(runtime_dir):
    """docich#5186: a terminal unknown gold/reserve read is named, not high confidence."""
    value = _chikujou_state()
    note(runtime_dir, 999, 'chikujou_affordability_unverified', month='1-1',
         chapter=10, observed_metric={'skipped': True, 'waits': 4,
                                      'gold_readable': False, 'reserve_readable': False})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'medium'
    assert record['confidence_reasons'] == ['chikujou_affordability_unverified']
    assert record['chikujou_affordability_unverified'] is True
    assert '築城資金の確認: 未完了' in audit.render(record)
    assert '資金確認未完了' in audit.render_comment(record)


def test_chikujou_affordability_wait_without_terminal_skip_stays_high(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 999, 'chikujou_affordability_wait', month='1-1',
         chapter=10, observed_metric={'waits': 1, 'skipped': False})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1',
                    'reason': '月一の購入を終了', 'at': 1000}], now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['chikujou_affordability_unverified'] is False


def test_chikujou_cost_decline_in_prior_observation_suppresses_alarm(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 999, 'chikujou_declined', month='1-1',
         chapter=10, reason=audit._CHIKUJOU_COST_DECLINE)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}],
                  now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_chikujou_prior_decline_followed_by_reopen_still_reports(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 998, 'chikujou_declined', month='1-1',
         chapter=10, reason=audit._CHIKUJOU_COST_DECLINE)
    note(runtime_dir, 999, 'chikujou_confirm', month='1-1', chapter=10)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}],
                  now=1000)
    assert audit.load_incidents(runtime_dir)[0]['kind'] == 'chikujou_available_at_end'


def test_chikujou_unreadable_in_prior_observation_downgrades(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 999, 'chikujou_menu_unreadable', month='1-1',
         chapter=10, observed_metric={'skipped': True})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}],
                  now=1000)
    assert audit.load_incidents(runtime_dir)[0]['confidence'] == 'medium'


def test_chikujou_prior_other_month_does_not_suppress(runtime_dir):
    value = _chikujou_state()
    note(runtime_dir, 999, 'chikujou_declined', month='1-0',
         chapter=10, reason=audit._CHIKUJOU_COST_DECLINE)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'month_done', 'month': '1-1', 'at': 1000}],
                  now=1000)
    assert audit.load_incidents(runtime_dir)[0]['confidence'] == 'high'


def test_chikujou_menu_unreadable_retry_without_skip_stays_high(runtime_dir):
    value = _chikujou_state()
    audit.observe(runtime_dir, audit.capture(value), value,
                  [{'decision': 'chikujou_menu_unreadable', 'month': '1-1', 'at': 999,
                    'observed_metric': {'skipped': False, 'waits': 1}},
                   {'decision': 'month_done', 'month': '1-1', 'at': 1000}], now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    assert record['confidence'] == 'high'
    assert record['chikujou_menu_unreadable'] is False


def test_chikujou_month_end_is_reported_once(runtime_dir):
    value = _chikujou_state()
    record = {'decision': 'month_done', 'month': '1-1', 'at': 1000}
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1100)
    assert len(audit.load_incidents(runtime_dir)) == 1


def boss_state(chapter=9, month='1-1', tick=0, *, launches=0, world=None,
               include_home=True, boss_wave=None):
    if world is None:
        world = {'garrison': {'S': ['G', 'H']}, 'sorties': {},
                 'launched_orders': {}, 'gold': 10}
    value = state(chapter, month, tick, world=world)
    bosses = set(chart.boss_sites(chapter))
    normal = [name for name in chart.castles(chapter) if name not in bosses]
    if not include_home:
        normal = [name for name in normal if name != chart.home_castle(chapter)]
    value['policy']['captured'] = normal
    value['policy']['lost'] = []
    value['policy']['month_sorties'] = {'scope': [chapter, month], 'launches': launches}
    if boss_wave is not None:
        value['policy']['boss_wave_generals'] = boss_wave
    return value


def run_boss_month(runtime, chapter, month, start, count, *, launches=0, boss_at=None,
                   world=None, include_home=True, boss_wave=None, pursuit_at=None):
    last = None
    for index in range(count):
        at = start + index * STEP
        last = boss_state(chapter, month, index, launches=launches, world=world,
                          include_home=include_home, boss_wave=boss_wave)
        audit.observe(runtime, audit.capture(last), last, [], now=at)
        if boss_at == index:
            note(runtime, at, 'order_launched', chart_step='A:1:M1',
                 purpose='boss', general='G', target='ボス')
        elif pursuit_at == index:
            note(runtime, at, 'boss_pursuit_station_held', chart_step='A:1:M1',
                 general='G')
        else:
            note(runtime, at)
    return last


def test_boss_phase_month_with_zero_boss_sorties_is_recorded(runtime_dir):
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_sortie'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True
    assert record['boss_month']['boss_name'] == chart.BOSSES[9]
    assert record['boss_month']['departures'] == 0
    # A phase that began before the month covers it whole (docich#5120).
    assert record['boss_month']['phase_sufficient'] is True
    assert record['boss_month']['in_month_s'] >= audit.MIN_BOSS_PHASE_SECONDS
    assert record['boss_month']['in_month_observations'] >= audit.MIN_BOSS_PHASE_OBSERVATIONS
    assert 'ボスフェーズで月内ボス出撃ゼロ' in audit._issue_title(record)
    assert '### ボスフェーズ月次' in audit.render(record)


def run_boss_month_holding(runtime, chapter, month, start, count, present):
    last = None
    for index in range(count):
        at = start + index * STEP
        last = boss_state(chapter, month, index)
        audit.observe(runtime, audit.capture(last), last, [], now=at)
        note(runtime, at, 'boss_companion_required', chart_step='A:1:M1',
             observed_metric={'present': present, 'hero_forbidden': True})
    return last


def test_boss_zero_held_for_a_hero_only_source_is_not_auto_filed(runtime_dir):
    # Owner 2026-12-12: the hero never sorties alone against a boss, so a
    # month at zero because the source listed only him is accepted.
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    old = run_boss_month_holding(runtime_dir, 9, '1-2', 1200, 100, [chart.HERO])
    boundary(runtime_dir, old, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'no_source' in record['confidence_reasons']
    assert record['auto_file'] is False


def test_boss_zero_held_with_another_general_listed_is_still_filed(runtime_dir):
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    old = run_boss_month_holding(runtime_dir, 9, '1-2', 1200, 100, [chart.HERO, 'G'])
    boundary(runtime_dir, old, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_sortie'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True


@pytest.mark.parametrize('input_sent,expected_kind,expected_confidence,auto_file', [
    (True, 'boss_month_zero_unverified', 'medium', False),
    (False, 'boss_month_zero_sortie', 'high', True),
    (None, 'boss_month_zero_unverified', 'medium', False),
])
def test_boss_zero_with_a_sent_but_unconfirmed_departure_is_not_auto_filed(
        runtime_dir, input_sent, expected_kind, expected_confidence, auto_file):
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    last = None
    for index in range(100):
        at = 1200 + index * STEP
        last = boss_state(9, '1-2', index)
        audit.observe(runtime_dir, audit.capture(last), last, [], now=at)
        if index == 80:
            note(runtime_dir, at, 'sortie_departure_requested', chart_step='A:1:M1',
                 general='G', target='ボス')
        elif index == 81:
            note(runtime_dir, at, 'order_launched_unconfirmed', chart_step='A:1:M1',
                 general='G', target=None, planned_target='ボス',
                 observed_metric=({} if input_sent is None
                                  else {'departure_input_sent': input_sent}))
        else:
            note(runtime_dir, at)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == expected_kind
    assert record['confidence'] == expected_confidence
    assert record['auto_file'] is auto_file
    assert record['boss_month']['ambiguous_departure_inputs'] == (0 if input_sent is False else 1)
    assert ('departure_input_unconfirmed' in record['confidence_reasons']) is (input_sent is not False)


def test_boss_zero_ambiguous_departure_input_is_resolved_by_cancellation(runtime_dir):
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    last = None
    for index in range(100):
        at = 1200 + index * STEP
        last = boss_state(9, '1-2', index)
        audit.observe(runtime_dir, audit.capture(last), last, [], now=at)
        if index == 80:
            note(runtime_dir, at, 'sortie_departure_requested', chart_step='A:1:M1',
                 general='G', target='ボス')
        elif index == 81:
            note(runtime_dir, at, 'order_launched_unconfirmed', chart_step='A:1:M1',
                 general='G', target=None, planned_target='ボス',
                 observed_metric={'departure_input_sent': True})
        elif index == 82:
            note(runtime_dir, at, 'sortie_cancelled_observed', chart_step='A:1:M1',
                 general='G', source='イソ', target=None,
                 observed_metric={'target': 'ボス', 'purpose': 'boss'})
        else:
            note(runtime_dir, at)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_sortie'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True
    assert record['boss_month']['ambiguous_departure_inputs'] == 0
    assert 'departure_input_unconfirmed' not in record['confidence_reasons']


def test_ambiguous_departure_inputs_are_tracked_per_attempt():
    rows = []
    for input_sent in (True, True, False):
        rows.extend([
            {'decision': 'sortie_departure_requested', 'chart_step': 'A:1:M1',
             'observed_metric': {'target': 'ボス', 'purpose': 'boss'}},
            {'decision': 'order_launched_unconfirmed', 'chart_step': 'A:1:M1',
             'observed_metric': {'departure_input_sent': input_sent, 'target': 'ボス'}},
        ])
    rows.append({'decision': 'sortie_cancelled_observed', 'chart_step': 'A:1:M1',
                 'observed_metric': {'target': 'ボス', 'purpose': 'boss'}})
    assert audit._ambiguous_boss_departures_unconfirmed(rows, 9) == 2
    rows.append({'decision': 'sortie_cancelled_observed', 'chart_step': 'A:1:M1',
                 'observed_metric': {'target': 'ボス', 'purpose': 'boss'}})
    assert audit._ambiguous_boss_departures_unconfirmed(rows, 9) == 1
    rows.append({'decision': 'sortie_cancelled_observed', 'chart_step': 'A:1:M1',
                 'observed_metric': {'target': 'ボス', 'purpose': 'boss'}})
    assert audit._ambiguous_boss_departures_unconfirmed(rows, 9) == 0


def test_boss_pursuit_probe_rows_are_not_wave_placement_evidence():
    assert not audit._boss_pursuit_placed([
        {'decision': 'boss_pursuit_queued'},
        {'decision': 'boss_pursuit_unverified'},
        {'decision': 'boss_pursuit_redirected'},
    ])
    assert audit._boss_pursuit_placed([
        {'decision': 'boss_pursuit_station_held'},
    ])


def test_boss_zero_with_a_fresh_pursuit_wave_is_not_auto_filed(runtime_dir):
    # docich#7458 / g1740 ch9: once the boss leaves the castle, an already
    # launched wave can spend the month on the track being re-aimed.  Zero new
    # boss departures is then wave spacing, not proof that the bot failed to
    # sortie.  Keep the evidence unverified rather than silently ok.
    wave = {'G': {'step': 'A:1:M1', 'launched': 0, 'pursuit_tick': 98,
                  'unit_world': [668, 312], 'orbit_cell': [668, 312]}}
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, boss_wave=wave)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, boss_wave=wave), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, boss_wave=wave,
                         pursuit_at=40)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, boss_wave=wave), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'active_boss_wave' in record['confidence_reasons']
    assert 'active_boss_wave' in record['signals']
    assert record['auto_file'] is False


def test_boss_phase_month_with_a_boss_sortie_is_not_flagged(runtime_dir):
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100,
                         launches=1, boss_at=40)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400), 1380)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['last_close']['kind'] == 'ok'
    assert saved['pending'] is None


def test_boss_phase_month_with_a_confirmed_boss_launch_receipt_is_not_flagged(runtime_dir):
    """docich#6504: the roster/marker launch receipt carries its order target."""
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200), 1200)
    last = None
    for index in range(100):
        at = 1200 + index * STEP
        last = boss_state(9, '1-2', index, launches=1)
        audit.observe(runtime_dir, audit.capture(last), last, [], now=at)
        if index == 40:
            note(runtime_dir, at, 'sortie_launch_confirmed', chart_step='A:1:M1',
                 general='G', observed_metric={'target': 'ボス', 'purpose': None})
        else:
            note(runtime_dir, at)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), 1380)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['last_close']['kind'] == 'ok'
    assert saved['pending'] is None


def boss_wave_world(roster):
    return {'garrison': roster,
            'sorties': {'A:old:M1': {'status': 'en_route', 'tick': 0,
                                     'general': 'G', 'target': 'ボス',
                                     'purpose': 'attack'}},
            'launched_orders': {}, 'gold': 10}


def test_boss_zero_with_no_measured_source_is_unverified(runtime_dir):
    # Chapter 9's only legal boss source is the final corridor castle; a
    # measured singleton there is wave spacing/consolidation evidence, not a
    # launchable source.
    world = boss_wave_world({list(chart.corridor(9))[-1]: ['D']})
    world['sorties'] = {}
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, world=world), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, launches=1, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'no_source' in record['confidence_reasons']
    assert 'no_source' in record['signals']
    assert record['auto_file'] is False


def test_boss_zero_with_live_wave_and_a_staffed_source_stays_high(runtime_dir):
    world = boss_wave_world({'S': ['D', 'E']})
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, world=world), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, launches=1, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_sortie'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True


def ch9_gather_roster(final_names, *, rear_names=('D', 'E')):
    road = list(chart.corridor(9))
    roster = {castle: [] for castle in road}
    roster[road[3]] = list(rear_names)
    roster[road[-1]] = list(final_names)
    return roster


def test_boss_zero_ch9_rear_pair_is_not_a_legal_boss_source(runtime_dir):
    # docich#6490: with the road complete, a pair at サヌト can only walk
    # toward イデ！; it cannot launch a boss wave through the cliffs.
    world = boss_wave_world(ch9_gather_roster(['F']))
    world['sorties'] = {}
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, world=world), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, launches=1, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'no_source' in record['confidence_reasons']
    assert record['auto_file'] is False


def test_boss_zero_ch9_home_is_implicitly_owned_for_corridor_scope(runtime_dir):
    world = boss_wave_world(ch9_gather_roster(['F']))
    world['sorties'] = {}
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, world=world,
                         include_home=False)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, world=world,
                                          include_home=False), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, launches=1,
                         world=world, include_home=False)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, world=world,
                                          include_home=False), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'no_source' in record['confidence_reasons']
    assert record['auto_file'] is False


def test_boss_zero_ch9_final_corridor_pair_stays_high(runtime_dir):
    world = boss_wave_world(ch9_gather_roster(['F', 'G'], rear_names=()))
    world['sorties'] = {}
    old = run_boss_month(runtime_dir, 9, '1-1', 1000, 100, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-2', 200, world=world), 1200)
    old = run_boss_month(runtime_dir, 9, '1-2', 1200, 100, launches=1, world=world)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_sortie'
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True


def run_boss_month_tail(runtime, chapter, month, start, count, tail, *,
                        tail_step=0.2):
    """A month that enters the boss phase only for its last observations."""
    last = None
    for index in range(count):
        at = start + index * STEP
        last = state(chapter, month, index)
        audit.observe(runtime, audit.capture(last), last, [], now=at)
        note(runtime, at)
    tail_start = start + count * STEP + 0.5
    for index in range(tail):
        at = tail_start + index * tail_step
        last = boss_state(chapter, month, 1000 + index)
        audit.observe(runtime, audit.capture(last), last, [], now=at)
        note(runtime, at)
    return last, tail_start + (tail - 1) * tail_step


def test_boss_phase_beginning_at_the_month_end_is_unverified(runtime_dir):
    # docich#5120: the phase began ~7 s before the month closed with dozens
    # of dense observations, so zero boss departures proved nothing.
    old = run_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(9, '1-2', 200), 1200)
    last, tail_at = run_boss_month_tail(runtime_dir, 9, '1-2', 1200, 100, 30)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), tail_at + 10)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'low'
    assert 'short_boss_phase' in record['confidence_reasons']
    assert record['auto_file'] is False
    month = record['boss_month']
    assert month['phase_sufficient'] is False
    assert month['in_month_s'] < audit.MIN_BOSS_PHASE_SECONDS
    assert month['in_month_observations'] >= audit.MIN_BOSS_PHASE_OBSERVATIONS


def test_a_two_minute_late_month_boss_window_is_still_unverified(runtime_dir):
    # docich#7084: dense quarter-second observations gave 91 rows in only
    # 120.3 s.  The rows also showed a carry-over move sortie and a monthly
    # duel consuming that short window, so zero boss departures proved no
    # persistent boss-sortie stall.
    old = run_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(9, '1-2', 200), 1200)
    last, tail_at = run_boss_month_tail(runtime_dir, 9, '1-2', 1200, 100, 75,
                                        tail_step=1.5)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), tail_at + 10)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert record['confidence'] == 'low'
    assert 'short_boss_phase' in record['confidence_reasons']
    assert record['auto_file'] is False
    assert 120 < record['boss_month']['in_month_s'] < audit.MIN_BOSS_PHASE_SECONDS
    assert record['boss_month']['in_month_observations'] >= audit.MIN_BOSS_PHASE_OBSERVATIONS
    assert record['boss_month']['phase_sufficient'] is False


def test_boss_phase_first_seen_at_the_boundary_is_unverified(runtime_dir):
    # No in-month tracker: the phase cannot be proven to have given the
    # bot any window at all, so the month is unverified, not zero.
    old = run_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(9, '1-2', 200), 1200)
    old = run_month(runtime_dir, 9, '1-2', 1200, 100)
    boundary(runtime_dir, old, boss_state(9, '1-3', 400), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'boss_month_zero_unverified'
    assert 'short_boss_phase' in record['confidence_reasons']
    assert record['auto_file'] is False
    assert record['boss_month']['phase_sufficient'] is False
    assert record['boss_month']['in_month_s'] is None
    assert record['boss_month']['in_month_observations'] is None


def test_the_month_guard_does_not_suppress_boss_no_battle(runtime_dir):
    old = run_month(runtime_dir, 9, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(9, '1-2', 200), 1200)
    last, tail_at = run_boss_month_tail(runtime_dir, 9, '1-2', 1200, 100, 30)
    boundary(runtime_dir, last, boss_state(9, '1-3', 400), tail_at + 10)
    # The guard downgrades the closed month, but the phase tracker keeps
    # running into the next month, so a later stall still reports.
    at = tail_at + 10
    while at < tail_at + audit.BOSS_NO_BATTLE_SECONDS + 30:
        at += STEP
        value = boss_state(9, '1-3', int(at))
        audit.observe(runtime_dir, audit.capture(value), value, [], now=at)
        note(runtime_dir, at)
    kinds = [record['kind'] for record in audit.load_incidents(runtime_dir)]
    assert 'boss_phase_no_battle' in kinds
    assert 'boss_month_zero_unverified' in kinds
    assert 'boss_month_zero_sortie' not in kinds


def _kikan_record(choice='きかん', move='here'):
    return {'decision': 'camp_recall_cursor',
            'observed_metric': {'current': [72, 31, choice],
                                'choice': choice, 'move': move},
            'reason': '野営の実手カーソルを帰還項目へ合わせる', 'at': 1000}


def test_recall_kikan_selection_is_classified():
    event = audit._recall_kikan_event(_kikan_record())
    assert event is not None
    assert event['choice'] == 'きかん'
    assert audit._recall_kikan_event(_kikan_record(choice='いどう')) is None
    assert audit._recall_kikan_event(_kikan_record(move='down')) is None


def test_recall_kikan_selection_is_recorded_and_titled(runtime_dir):
    value = state(10, '1-1', 0,
                  flow={'recall': {'stage': 'menu', 'target': [135, 125],
                                   'goal': 'アルマムーン', 'general': 'カシュー'}})
    value['policy']['y_jumps'] = {'RECALL:target': 1}
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value, [_kikan_record()],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'recall_kikan_selected'
    assert record['auto_file'] is True
    assert record['recall_event']['goal'] == 'アルマムーン'
    assert record['recall_event']['general'] == 'カシュー'
    assert '「きかん」を選択' in audit._issue_title(record)
    assert '### 帰還手段' in audit.render(record)
    assert len(seen) == 1


def test_recall_kikan_is_reported_once_per_episode(runtime_dir):
    value = state(10, '1-1', 0,
                  flow={'recall': {'stage': 'menu', 'target': [135, 125],
                                   'goal': 'アルマムーン', 'general': 'カシュー'}})
    record = _kikan_record()
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1100)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_recall_with_idou_is_not_recorded(runtime_dir):
    value = state(10, '1-1', 0,
                  flow={'recall': {'stage': 'menu', 'target': [135, 125],
                                   'goal': 'アルマムーン'}})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_kikan_record(choice='いどう')], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_the_idou_y_route_emits_no_kikan_incident(runtime_dir):
    """docich#5105: the real menu flow now confirms いどう for every recall
    (owner 2026-11-19: きかん禁止・いどう→Y), so its camp_recall_cursor
    records can never produce recall_kikan_selected."""
    from docich.hanjuku.flows import recall as recall_flow
    from test_hanjuku_chart_bot import camp_menu
    mem = {'chapter': 10, 'tick': 100, '_records': [],
           'recall': {'stage': 'menu', 'steps': 0, 'target': [135, 125],
                      'general': 'カシュー'}}
    for selected in (3, 2, 1, 0):
        mem.setdefault('recall', {})['stage'] = 'menu'
        mem['recall']['steps'] = 0
        assert recall_flow.camp_recall_step(camp_menu(selected), mem, None)
    assert not any((r.get('observed_metric') or {}).get('choice') == 'きかん'
                   for r in mem['_records'])
    value = state(10, '1-1', 0,
                  flow={'recall': {'stage': 'dest', 'target': [135, 125],
                                   'general': 'カシュー'}})
    audit.observe(runtime_dir, audit.capture(value), value,
                  [r for r in mem['_records']
                   if r['decision'] == 'camp_recall_cursor'], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_corner_stall_is_recorded_and_titled(runtime_dir):
    value = state(10, '1-1', 0)
    value['terminal_reason'] = 'screen_stalled'
    value['unchanged_seconds'] = 300
    value['actions_sent'] = 17
    value['phase'] = 'field'
    value['bot_version'] = 'synthetic-v1'
    value['terminal_evidence'] = {'terminal_reason': 'screen_stalled',
                                  'frame_sha256': 'a' * 64, 'tick': 99}
    record = audit.record_corner_stall(
        runtime_dir, reason='screen_stalled', run=value, identity=IDENTITY,
        rotation_request_id='req-1', now=1000, spawn=False)
    assert record['kind'] == 'corner_stalled'
    assert record['auto_file'] is True
    assert record['corner_stall']['unchanged_seconds'] == 300
    assert record['corner_stall']['rotation_request_id'] == 'req-1'
    assert '画面停滞でコーナー停止' in audit._issue_title(record)
    assert '### コーナー停止' in audit.render(record)
    stored = audit.load_incidents(runtime_dir)
    assert len(stored) == 1


def test_corner_stall_projects_input_silence_owner_snapshot(runtime_dir):
    # docich#7479: three owner snapshots were recorded before the stop but the
    # incident body carried only their reason text, so the filing could not
    # name the screen/phase/owner without VM log access.
    note(runtime_dir, 940, 'input_silence_owner_snapshot', screen='text', phase='event',
         observed_metric={
             'silence_observations': 150, 'threshold': 150,
             'owners': {'battle': False, 'menu_open_grace': False, 'recall': True},
             'sortie_launch_pending': None, 'frozen_streak': 0,
             'active_plan': 'A:bbcb646a:M9e9679',
         })
    run = {
        'unchanged_seconds': 300.1,
        'actions_sent': 40713,
        'phase': 'event',
        'bot_version': 'synthetic-v1',
        'terminal_evidence': {'terminal_reason': 'screen_stalled',
                              'frame_sha256': 'e' * 64, 'tick': 11},
    }

    record = audit.record_corner_stall(
        runtime_dir, reason='screen_stalled', run=run, identity=IDENTITY,
        now=1000, spawn=False)

    silence = record['corner_stall']['input_silence']
    assert silence['screen'] == 'text'
    assert silence['phase'] == 'event'
    assert silence['owners'] == {'battle': False, 'menu_open_grace': False, 'recall': True}
    assert silence['active_plan'] == 'A:bbcb646a:M9e9679'
    body = audit.render(record)
    assert '無入力 owner' in body
    assert 'screen text' in body
    assert 'phase event' in body


def test_corner_stall_without_silence_snapshot_has_no_owner_line(runtime_dir):
    run = {
        'unchanged_seconds': 300.1,
        'actions_sent': 5,
        'phase': 'field',
        'bot_version': 'synthetic-v1',
        'terminal_evidence': {'terminal_reason': 'screen_stalled',
                              'frame_sha256': 'f' * 64, 'tick': 12},
    }

    record = audit.record_corner_stall(
        runtime_dir, reason='screen_stalled', run=run, identity=IDENTITY,
        now=1000, spawn=False)

    assert record['corner_stall']['input_silence'] is None
    assert '無入力 owner' not in audit.render(record)


def test_corner_stall_uses_terminal_policy_float_seconds_and_wide_decision_window(runtime_dir):
    final_state = state(
        2, '5-2', 456,
        plan={'orders': {'2-B1': 'pending'}, 'chart_plan': {}},
        world={'garrison': {'アルマムーン': ['どうし', 'カシュー']},
               'sorties': {}, 'launched_orders': {}, 'gold': 0},
        flow={'recall': {'stage': 'Y_ROUTE', 'general': 'カシュー'}},
    )
    (runtime_dir / 'hanjuku_bot.json').write_text(
        json.dumps(final_state, ensure_ascii=False), encoding='utf-8')
    note(runtime_dir, 690, 'situation_held', reason='停滞開始直前の判断')
    run = {
        'unchanged_seconds': 301.4,
        'actions_sent': 12,
        'phase': 'month_menu',
        'bot_version': 'synthetic-v1',
        'terminal_evidence': {'terminal_reason': 'screen_stalled',
                              'frame_sha256': 'd' * 64, 'tick': 456},
    }

    record = audit.record_corner_stall(
        runtime_dir, reason='screen_stalled', run=run, identity=IDENTITY,
        now=1000, spawn=False)

    assert record['chapter'] == 2
    assert record['month'] == '5-2'
    assert record['corner_stall']['unchanged_seconds'] == 301.4
    assert record['corner_stall']['tick'] == 456
    assert record['world']['garrison']['アルマムーン'] == ['どうし', 'カシュー']
    assert record['plan']['orders'] == {'2-B1': 'pending'}
    assert record['flow']['recall']['stage'] == 'Y_ROUTE'
    assert [row['decision'] for row in record['decisions']['before']] == ['situation_held']


def test_input_stall_decision_window_uses_input_idle_time(runtime_dir):
    final_state = state(2, '5-2', 456)
    (runtime_dir / 'hanjuku_bot.json').write_text(
        json.dumps(final_state, ensure_ascii=False), encoding='utf-8')
    note(runtime_dir, 350, 'situation_held', reason='最後の入力へつながる判断')
    run = {
        'unchanged_seconds': 0.0,
        'observed_monotonic': 1000.0,
        'last_input_monotonic': 300.0,
        'actions_sent': 12,
        'phase': 'field',
        'terminal_evidence': {'terminal_reason': 'input_stalled',
                              'frame_sha256': 'e' * 64, 'tick': 456},
    }

    record = audit.record_corner_stall(
        runtime_dir, reason='input_stalled', run=run, identity=IDENTITY,
        now=1000, spawn=False)

    assert [row['decision'] for row in record['decisions']['before']] == ['situation_held']


def test_corner_stall_is_recorded_once(runtime_dir):
    value = state(10, '1-1', 0)
    value['terminal_reason'] = 'input_stalled'
    value['terminal_evidence'] = {'frame_sha256': 'b' * 64}
    first = audit.record_corner_stall(
        runtime_dir, reason='input_stalled', run=value, identity=IDENTITY,
        now=1000, spawn=False)
    second = audit.record_corner_stall(
        runtime_dir, reason='input_stalled', run=value, identity=IDENTITY,
        now=1100, spawn=False)
    assert first['incident_id'] == second['incident_id']
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_non_stall_corner_reason_is_not_recorded(runtime_dir):
    value = state(10, '1-1', 0)
    assert audit.record_corner_stall(
        runtime_dir, reason='game_over', run=value, identity=IDENTITY,
        now=1000, spawn=False) is None
    assert audit.load_incidents(runtime_dir) == []


def test_game_over_is_recorded_and_titled(runtime_dir):
    final_state = state(10, '1-1', 88)
    final_state['policy']['captured'] = ['アルマムーン']
    final_state['policy']['lost'] = ['スタート']
    final_state['policy']['home_lost'] = True
    final_state['policy']['battle'] = {
        'ally': 'どうし', 'enemy': '完熟大魔王', 'castle': 'ヘリオポリス',
        'side': 'defense', 'step': 'A:terminal:M1',
        'ally_hp': 1, 'enemy_hp': 240, 'start_ally_hp': 90, 'start_enemy_hp': 348,
        'ally_hp_unread': True, 'ally_egg_summoned': True, 'ally_egg_lost': True,
        'cards_used': ['クースカン'], 'cards_selected': ['ノリウツール'],
        'planned_cards': ['クースカン', 'ノリウツール'],
    }
    (runtime_dir / 'hanjuku_bot.json').write_text(
        json.dumps(final_state, ensure_ascii=False), encoding='utf-8')
    note(runtime_dir, 999, 'battle_result', chart_step='10-A1', outcome='loss',
         ally='どうし', enemy='ボス兵', castle='ヘリオポリス', side='defense',
         observed_metric={'ally_hp': 0, 'enemy_hp': 20},
         target='ボス', reason='最終戦に敗北')
    note(runtime_dir, 999.5, 'battle_transition_frame', chart_step='10-A1',
         ally='どうし', enemy='完熟大魔王', castle='ヘリオポリス', side='defense',
         observed_metric={
             'dark25': 0.982, 'battle_edge_dark70': 0.5,
             'battle_paper_left': 0.0, 'battle_paper_right': 0.125,
             'pending': ['successor_seen', 'command_open_pending'],
             'text_chars': 0, 'battle_panel_present': False,
             'hand_present': False, 'frame_sha256_12': 'abcdef123456',
         },
         reason='暗転')
    terminal = {
        'terminal_reason': 'game_over',
        'terminal_evidence': 'title_return_after_gameplay',
        'frame_sha256': 'c' * 64,
        'observed_at': 1000.0,
        'observed_monotonic': 200.0,
        'title_since': 197.0,
        'title_count': 3,
        'phase': 'title',
        'observations': 88,
        'actions_sent': 70,
        'battles_started': 4,
        'battles_finished': 4,
    }
    review = {'file': 'hanjuku_chart_review.json', 'proposals': 2,
              'by_type': {'review_base_step': 2}, 'off_chart_requests': 1,
              'adjusted_orders': 3, 'battle_outcomes': 4,
              'unattributed_battles': 1}
    record = audit.record_game_over(
        runtime_dir, run=terminal, identity=IDENTITY,
        rotation_request_id='req-game-over', terminal_evidence=terminal,
        chart_review=review, now=1000, spawn=False)
    assert record['kind'] == 'game_over'
    assert record['auto_file'] is True
    assert record['chapter'] == 10
    assert record['month'] == '1-1'
    over = record['game_over']
    assert over['observations'] == 88
    assert over['title_hold_s'] == 3.0
    assert over['lost'] == ['スタート']
    assert over['chart_review']['proposals'] == 2
    terminal_battle = over['terminal_battle']
    assert terminal_battle['ally'] == 'どうし'
    assert terminal_battle['enemy'] == '完熟大魔王'
    assert terminal_battle['ally_hp'] == 1
    assert terminal_battle['ally_hp_unread'] is True
    assert terminal_battle['cards_used'] == ['クースカン']
    assert 'ゲームオーバー' in audit._issue_title(record)
    body = audit.render(record)
    assert '### 終端の進行中戦闘' in body
    assert 'どうし vs 完熟大魔王' in body
    assert 'ally_hp_unread=True' in body
    assert '### chart review' in body
    assert 'battle_result' in body
    assert 'どうしvsボス兵' in body
    assert 'HP=0/20' in body
    assert 'visual<dark=0.982,edge=0.5,paperL=0.0,paperR=0.125,text=0,panel=0,hand=0,pending=successor_seen+command_open_pending,frame=abcdef123456>' in body
    assert '最終戦に敗北' in body
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_battle_transition_metric_is_bounded_for_issue_rendering():
    metric = audit._bounded_battle_transition_metric({
        'dark25': 0.5,
        'battle_edge_dark70': 0.25,
        'battle_paper_left': 0.0,
        'battle_paper_right': 1.0,
        'text_chars': 12,
        'battle_panel_present': True,
        'hand_present': False,
        'pending': ['successor_seen', '../secret', 'card_flow:select'],
        'frame_sha256_12': 'abcdef123456',
        'raw_text': 'secret-comment',
        'path': '/home/ubuntu/example',
    })
    assert metric == {
        'dark25': 0.5,
        'battle_edge_dark70': 0.25,
        'battle_paper_left': 0.0,
        'battle_paper_right': 1.0,
        'text_chars': 12,
        'battle_panel_present': True,
        'hand_present': False,
        'pending': ['successor_seen', 'card_flow:select'],
        'frame_sha256_12': 'abcdef123456',
    }
    assert audit._bounded_battle_transition_metric({'dark25': 2, 'raw_text': 'x'}) is None


def test_game_over_is_recorded_once(runtime_dir):
    terminal = {'terminal_reason': 'game_over', 'frame_sha256': 'd' * 64,
                'observed_at': 1000.0, 'observations': 10}
    first = audit.record_game_over(
        runtime_dir, run=terminal, identity=IDENTITY,
        terminal_evidence=terminal, now=1000, spawn=False)
    second = audit.record_game_over(
        runtime_dir, run=terminal, identity=IDENTITY,
        terminal_evidence=terminal, now=1100, spawn=False)
    assert first['incident_id'] == second['incident_id']
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_game_over_files_a_github_issue(runtime_dir):
    from docich.corner_issue_setting import issue_title_for
    terminal = {'terminal_reason': 'game_over', 'frame_sha256': 'e' * 64,
                'observed_at': 1000.0, 'observations': 10}
    audit.record_game_over(
        runtime_dir, run=terminal, identity=IDENTITY,
        terminal_evidence=terminal, now=1000, spawn=False)
    gh = FakeGh()
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'created'
    create = [call for call in gh.calls if call[:2] == ['issue', 'create']][0]
    title = create[create.index('--title') + 1]
    assert title.startswith(issue_title_for('hanjuku-hero', '[半熟英雄] ゲームオーバー:'))
    assert '--label' in create and 'auto-generated' in create


def test_retro_corner_records_screen_stall_before_teardown():
    text = (Path(__file__).resolve().parents[1] / 'src/docich/retro_corner.py').read_text(
        encoding='utf-8')
    assert 'record_game_over' in text
    assert 'record_corner_stall' in text
    assert "screen_stalled', 'input_stalled'" in text
    assert 'from .hanjuku import month_audit' in text


def _menu_state(menu=True):
    value = state(10, '1-1', 0)
    value['screen_kind'] = 'battle_menu' if menu else 'battle'
    value['policy']['battle'] = {
        'general': 'カシュー', 'step': 'A:1:M1',
        'ally_hp': 30, 'enemy_hp': 40, 'side': 'attack',
    }
    return value


def test_battle_menu_closed_without_action_is_recorded(runtime_dir):
    before = _menu_state(False)
    opened = _menu_state(True)
    audit.observe(runtime_dir, audit.capture(before), opened, [], now=1000)
    closed = _menu_state(False)
    seen = []
    audit.observe(runtime_dir, audit.capture(opened), closed,
                  [{'decision': 'battle_egg_conserve', 'at': 1001,
                    'reason': '卵を温存して戻る'}], now=1001,
                  on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'battle_menu_wasted'
    assert record['battle_menu']['close_decision'] == 'battle_egg_conserve'
    assert record['auto_file'] is True
    assert '戦闘Bメニューを無駄に開閉' in audit._issue_title(record)
    assert '### 戦闘Bメニュー' in audit.render(record)
    assert len(seen) == 1


def test_battle_menu_with_action_is_not_recorded(runtime_dir):
    before = _menu_state(False)
    opened = _menu_state(True)
    audit.observe(runtime_dir, audit.capture(before), opened, [], now=1000)
    closed = _menu_state(False)
    audit.observe(runtime_dir, audit.capture(opened), closed,
                  [{'decision': 'battle_card_selected', 'at': 1001},
                   {'decision': 'battle_egg_conserve', 'at': 1001}], now=1001)
    assert audit.load_incidents(runtime_dir) == []


def test_battle_one_hit_close_is_not_recorded(runtime_dir):
    before = _menu_state(False)
    opened = _menu_state(True)
    audit.observe(runtime_dir, audit.capture(before), opened, [], now=1000)
    closed = _menu_state(False)
    audit.observe(runtime_dir, audit.capture(opened), closed,
                  [{'decision': 'battle_one_hit_menu_close', 'at': 1001}], now=1001)
    assert audit.load_incidents(runtime_dir) == []


def test_battle_menu_close_without_close_decision_is_not_recorded(runtime_dir):
    before = _menu_state(False)
    opened = _menu_state(True)
    audit.observe(runtime_dir, audit.capture(before), opened, [], now=1000)
    closed = _menu_state(False)
    audit.observe(runtime_dir, audit.capture(opened), closed, [], now=1001)
    assert audit.load_incidents(runtime_dir) == []


def test_battle_menu_waste_is_cooled_down(runtime_dir):
    for start in (1000, 1100):
        before = _menu_state(False)
        opened = _menu_state(True)
        audit.observe(runtime_dir, audit.capture(before), opened, [], now=start)
        closed = _menu_state(False)
        audit.observe(runtime_dir, audit.capture(opened), closed,
                      [{'decision': 'battle_egg_conserve', 'at': start + 1}],
                      now=start + 1)
    assert len(audit.load_incidents(runtime_dir)) == 1


def _cards_state(*, stock=None, purpose='attack', cards=None):
    value = state(10, '1-1', 0)
    value['policy']['card_stock'] = {'ノリウツール': 96} if stock is None else stock
    value['policy']['plan'] = {'orders': {}, 'chart_plan': {'orders': [{
        'step': 'A:1:M1', 'purpose': purpose, 'source': 'アルマムーン',
        'target': 'タタール', 'general': 'カシュー', 'cards': cards or [],
    }]}}
    return value


def _launch_record(purpose='attack'):
    return {'decision': 'order_launched', 'chart_step': 'A:1:M1',
            'general': 'カシュー', 'purpose': purpose, 'target': 'タタール',
            'reason': '出撃', 'at': 1000}


def _measured_empty_kit(value):
    value['policy']['plan']['order_context'] = {'A:1:M1': {
        'observed_metric': {'general': 'カシュー', 'cards': []}}}
    value['policy']['world']['launched_orders'] = {'A:1:M1': {
        'general': 'カシュー', 'source': 'アルマムーン', 'target': 'タタール',
        'cards': [], 'departure_binding': {'general': 'カシュー',
                                           'source': 'アルマムーン', 'cards': []}}}


def test_sortie_without_cards_despite_stock_is_recorded(runtime_dir):
    value = _cards_state()
    _measured_empty_kit(value)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'sortie_without_cards'
    assert record['sortie_event']['inventory'] == {'ノリウツール': 96}
    assert record['sortie_event']['carried'] == []
    assert record['sortie_event']['carried_observed'] is True
    assert record['confidence'] == 'high'
    assert record['auto_file'] is True
    assert '切り札在庫があるのに非携行で出撃' in audit._issue_title(record)
    assert '### 切り札の非携行' in audit.render(record)
    assert '計画が空' in audit.render(record)
    assert len(seen) == 1


def test_sortie_without_cards_surfaces_autocarry_empty_evidence(runtime_dir):
    # docich#7361: 監査に渡る records は frame 分だけで、出撃時の評価は別 frame。
    # chapter 寿命の帳簿 autocarry_empty_recorded から detail を起票へ同梱する。
    value = _cards_state()
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': {
        'path': 'safe_cards', 'stock': {'ノリウツール': 96},
        'skip_reasons': {'ノリウツール': 'egg_drop'},
        'spent': [], 'dropped': [], 'limit': 3}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    entries = records[0]['sortie_event']['autocarry_empty']
    assert len(entries) == 1
    assert entries[0]['path'] == 'safe_cards'
    assert entries[0]['skip_reasons'] == {'ノリウツール': 'egg_drop'}
    rendered = audit.render(records[0])
    assert '出撃時の自動携行評価（safe_cards）' in rendered
    assert 'ノリウツール:egg_drop' in rendered


def test_sortie_without_cards_notes_missing_autocarry_evidence(runtime_dir):
    value = _cards_state()
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['sortie_event']['autocarry_empty'] == []
    assert 'cards_autocarry_empty なし' in audit.render(records[0])


def test_autocarry_empty_of_other_steps_is_not_attached(runtime_dir):
    value = _cards_state()
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:9:M9': {
        'path': 'safe_cards', 'stock': {'ノリウツール': 1}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['sortie_event']['autocarry_empty'] == []


def test_legacy_true_autocarry_entry_is_noted_without_detail(runtime_dir):
    # v2111 初期の帳簿は detail なしの True。事実だけを起票へ残す。
    value = _cards_state()
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': True}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    entries = records[0]['sortie_event']['autocarry_empty']
    assert entries[0]['detail_missing'] is True
    assert 'detail なし' in audit.render(records[0])


def test_anachronistic_stock_does_not_file(runtime_dir):
    # docich#7366: 月末在庫にキャトルミューがあっても、出撃時の自動携行評価
    # （chapter 寿命の帳簿）の在庫スナップショットに無ければ、その札は出撃
    # 後に台帳へ入ったもので、出撃時には携行できなかった。誤起票しない。
    value = _cards_state(stock={'キャトルミュー': 1, 'ノリウツール': 96})
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': {
        'path': 'normal_sortie_selector', 'stock': {'ノリウツール': 96},
        'spent': [], 'dropped': [], 'fixed': [], 'limit': 3}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    incidents = audit.load_incidents(runtime_dir)
    # ノリウツールは出撃時在庫にもあるので残留するが fallback 不適なら起票自体が消える。
    # 少なくともキャトルミューだけの在庫では起票されないことを直接検証する。
    for record in incidents:
        assert 'キャトルミュー' not in (record['sortie_event'].get('inventory') or {})


def test_anachronistic_only_card_files_nothing(runtime_dir):
    # 月末在庫がキャトルミューだけで出撃時スナップショットに無い場合、
    # 起票は完全に消える（#7366 の ch7 エピィと同じ構造）。
    value = _cards_state(stock={'キャトルミュー': 1})
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': {
        'path': 'normal_sortie_selector',
        'stock': {'ころぼぐんだん': 4, 'グリンボー': 9},
        'spent': [], 'dropped': [], 'fixed': [], 'limit': 3}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_card_in_departure_stock_still_files(runtime_dir):
    # 出撃時スナップショットにもある札は従来どおり起票される（時間整合）。
    value = _cards_state(stock={'ノリウツール': 96})
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': {
        'path': 'normal_sortie_selector', 'stock': {'ノリウツール': 96},
        'spent': [], 'dropped': [], 'fixed': [], 'limit': 3}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['sortie_event']['inventory'] == {'ノリウツール': 96}


def test_legacy_detail_missing_falls_back_to_month_end_stock(runtime_dir):
    # v2111 初期の detail なし帳簿では出撃時在庫を復元できないため、
    # 従来どおり月末在庫で判断する（後方互換）。
    value = _cards_state(stock={'ノリウツール': 96})
    _measured_empty_kit(value)
    value['policy']['autocarry_empty_recorded'] = {'A:1:M1': True}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['sortie_event']['inventory'] == {'ノリウツール': 96}


def test_non_boss_sortie_ignores_boss_only_stock(runtime_dir):
    # #5510: メガパタ is an ordinary chapter-3 castle. バルムンク is
    # boss-only, so its field count cannot make this an unarmed-sortie defect.
    value = _cards_state(stock={'バルムンク': 1}, purpose='attack',
                         cards=['ミックミー', 'ミックミー'])
    value['policy']['chapter'] = 3
    value['policy']['plan']['chart_plan']['orders'][0]['target'] = 'メガパタ'
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_boss_sortie_still_counts_boss_only_stock(runtime_dir):
    value = _cards_state(stock={'バルムンク': 1}, purpose='boss',
                         cards=['バルムンク'])
    value['policy']['chapter'] = 3
    value['policy']['plan']['chart_plan']['orders'][0]['target'] = 'ボス'
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record('boss')], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'sortie_without_cards'
    assert records[0]['sortie_event']['inventory'] == {'バルムンク': 1}


def test_sortie_without_cards_names_a_planned_kit(runtime_dir):
    # docich#5353: 計画に札があるのに携行できていない型は、計画が空の型と区別する。
    value = _cards_state(cards=['クースカン'])
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert records and '計画はあるが実測kitが空' in audit.render(records[0])


def test_uncarryable_remaining_stock_is_not_a_missed_carry(runtime_dir):
    """docich#7093: the raw field count included バグストーム, but カシュー
    holds an egg and may not carry it; the other positive rows are not safe
    fallback carries. That inventory cannot make the empty boss kit a defect.
    """
    stock = {'イッテツーン': 1, 'ダイチスイム': 1, 'バグストーム': 3}
    value = _cards_state(stock=stock, cards=['クースカン', 'ノリウツール'])
    value['policy']['chapter'] = 1
    value['policy']['plan']['chart_plan']['orders'][0]['target'] = 'けっかい'
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_carryable_fallback_stock_is_still_a_missed_carry(runtime_dir):
    stock = {'イッテツーン': 1, 'ダイチスイム': 1, 'バグストーム': 3}
    value = _cards_state(stock=stock, cards=['クースカン', 'ノリウツール'])
    value['policy']['chapter'] = 1
    order = value['policy']['plan']['chart_plan']['orders'][0]
    order.update(target='けっかい', general='バジル')
    _measured_empty_kit(value)
    value['policy']['plan']['order_context']['A:1:M1']['observed_metric']['general'] = 'バジル'
    launched = value['policy']['world']['launched_orders']['A:1:M1']
    launched['general'] = 'バジル'
    launched['departure_binding']['general'] = 'バジル'
    launch = {**_launch_record(), 'general': 'バジル'}
    audit.observe(runtime_dir, audit.capture(value), value, [launch], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert [record['kind'] for record in records] == ['sortie_without_cards']
    assert records[0]['sortie_event']['inventory'] == {'バグストーム': 3}


def test_sortie_with_carried_cards_is_not_recorded(runtime_dir):
    value = _cards_state()
    value['policy']['rare_card_kit'] = {'A:1:M1': ['ノリウツール']}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_move_without_cards_is_not_recorded(runtime_dir):
    value = _cards_state(purpose='move')
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_launch_record(purpose='move')], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_no_card_stock_is_not_recorded(runtime_dir):
    value = _cards_state(stock={})
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_sortie_without_cards_is_reported_once(runtime_dir):
    value = _cards_state()
    _measured_empty_kit(value)
    for now in (1000, 1100):
        audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=now)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_sortie_with_measured_kit_in_order_context_is_not_recorded(runtime_dir):
    value = _cards_state(cards=['クースカン', 'ノリウツール'])
    value['policy']['plan']['order_context'] = {'A:1:M1': {
        'observed_metric': {'general': 'カシュー',
                            'cards': ['クースカン', 'ノリウツール']}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_sortie_with_bound_kit_in_launched_orders_is_not_recorded(runtime_dir):
    value = _cards_state(cards=['クースカン', 'ノリウツール'])
    value['policy']['world']['launched_orders'] = {'A:1:M1': {
        'general': 'カシュー', 'source': 'アルマムーン', 'target': 'タタール',
        'cards': ['クースカン', 'ノリウツール'],
        'departure_binding': {'general': 'カシュー', 'source': 'アルマムーン',
                              'cards': ['クースカン', 'ノリウツール']}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_sortie_with_sortie_confirm_cards_is_not_recorded(runtime_dir):
    value = _cards_state(cards=['クースカン', 'ノリウツール'])
    confirm = {'decision': 'sortie_confirm', 'chart_step': 'A:1:M1',
               'general': 'カシュー', 'cards': ['クースカン', 'ノリウツール'],
               'at': 999}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [confirm, _launch_record()], now=1000)
    assert audit.load_incidents(runtime_dir) == []


def test_sortie_with_empty_measured_kit_is_recorded(runtime_dir):
    value = _cards_state(cards=['クースカン'])
    value['policy']['plan']['order_context'] = {'A:1:M1': {
        'observed_metric': {'general': 'カシュー', 'cards': []}}}
    value['policy']['world']['launched_orders'] = {'A:1:M1': {
        'general': 'カシュー', 'cards': [], 'departure_binding': {'cards': []}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'sortie_without_cards'


def test_empty_card_strings_do_not_count_as_measured_kit(runtime_dir):
    value = _cards_state(cards=['クースカン'])
    value['policy']['rare_card_kit'] = {'A:1:M1': ''}
    value['policy']['strong_card_kit'] = {'A:1:M1': '  '}
    value['policy']['plan']['order_context'] = {'A:1:M1': {
        'observed_metric': {'general': 'カシュー', 'cards': ['']}}}
    value['policy']['world']['launched_orders'] = {'A:1:M1': {
        'departure_binding': {'cards': ['  ']}}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'sortie_without_cards'


def test_sortie_with_unbound_snapshot_cards_is_unconfirmed(runtime_dir):
    # A snapshot without departure_binding may copy planned cards; absence of
    # a measured receipt must not be represented as an empty carried kit.
    value = _cards_state(cards=['クースカン'])
    value['policy']['world']['launched_orders'] = {'A:1:M1': {
        'general': 'カシュー', 'source': 'アルマムーン', 'target': 'タタール',
        'cards': ['クースカン']}}
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'sortie_kit_unconfirmed'
    assert record['confidence'] == 'low'
    assert record['confidence_reasons'] == ['carried_kit_unobserved']
    assert record['auto_file'] is False
    assert record['sortie_event']['carried'] is None
    assert record['sortie_event']['carried_observed'] is False
    assert '携行: 未確認' in audit.render(record)


def test_unconfirmed_sortie_does_not_cool_down_later_measured_empty_kit(runtime_dir):
    value = _cards_state(cards=['クースカン'])
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1000)
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()], now=1100)
    records = audit.load_incidents(runtime_dir)
    assert [record['kind'] for record in records] == [
        'sortie_kit_unconfirmed', 'sortie_without_cards']
    assert records[0]['auto_file'] is False
    assert records[1]['auto_file'] is True


def test_capture_reads_unmigrated_world_fields():
    state_value = state(1, '1-1', 10)
    state_value['policy']['world']['gold'] = None
    state_value['policy']['gold'] = 321
    state_value['policy']['captured'] = ['A']
    state_value['policy']['lost'] = ['B']
    state_value['policy']['castle_ownership'] = {'A': 'own'}
    state_value['policy']['sortie_history'] = [
        {'outcome': 'won', 'general': 'G', 'target': 'A', 'tick': 5}]
    value = audit.capture(state_value)
    assert value['world']['gold'] == 321
    assert value['world']['captured'] == ['A']
    assert value['world']['lost'] == ['B']
    assert value['world']['castle_ownership'] == {'A': 'own'}
    assert value['world']['sortie_history'][0]['outcome'] == 'won'


def test_render_puts_the_noise_note_before_the_table(runtime_dir):
    record = sealed_zero(runtime_dir)
    text = audit.render(record)
    assert text.index('定常的な保留') < text.index('| 時刻 |')


def test_render_contains_markers_and_evidence(runtime_dir):
    record = sealed_zero(runtime_dir)
    text = audit.render(record)
    key = audit._month_key(record)
    assert 'hanjuku-month-audit fingerprint=' in text
    assert f'occurrence={record["incident_id"]}' in text
    assert f'hanjuku-month-audit key={key[0]}/{key[1]}/{key[2]}' in text
    assert audit.TITLE_PREFIX in text
    assert '月内の決定' in text
    assert record['incident_id'] in text


def test_issue_title_uses_the_primary_signal():
    assert audit._issue_title({'chapter': 1, 'signature': 'unread'}) == (
        '[半熟英雄] 月内出撃ゼロ: ch1 未読画面で保留')
    assert audit._issue_title({'chapter': 2, 'signature': 'departure_failure'}) == (
        '[半熟英雄] 月内出撃ゼロ: ch2 出撃開始後に発射されない')


def test_render_comment_is_compact(runtime_dir):
    record = sealed_zero(runtime_dir)
    text = audit.render_comment(record)
    key = audit._month_key(record)
    assert '### 再発' in text
    assert f'occurrence={record["incident_id"]}' in text
    assert f'hanjuku-month-audit key={key[0]}/{key[1]}/{key[2]}' in text
    assert len(text) < 4000


def test_record_size_is_bounded(runtime_dir):
    record = sealed_zero(runtime_dir)
    assert len(json.dumps(record, ensure_ascii=False).encode('utf-8')) <= audit.MAX_RECORD_BYTES


class FakeGh:
    def __init__(self, issues=None, comments=None):
        self.issues = issues if issues is not None else []
        self.comments = comments if comments is not None else []
        self.calls = []
        self.comment_body = None

    def __call__(self, args):
        self.calls.append(list(args))
        if args[:2] == ['auth', 'status']:
            return 0, '', ''
        if args[:2] == ['issue', 'list']:
            state = args[args.index('--state') + 1] if '--state' in args else 'open'
            issues = list(self.issues)
            if state != 'all':
                issues = [issue for issue in issues
                          if str(issue.get('state') or 'open').lower() == state]
            if '--search' in args:
                query = args[args.index('--search') + 1]
                issues = [issue for issue in issues if query in (issue.get('body') or '')]
            return 0, json.dumps(issues), ''
        if args[:2] == ['issue', 'view']:
            return 0, json.dumps({'comments': self.comments}), ''
        if args[:2] == ['issue', 'create']:
            return 0, 'https://github.com/azumag/docich/issues/1', ''
        if args[:2] == ['issue', 'comment']:
            path = args[args.index('--body-file') + 1]
            self.comment_body = Path(path).read_text(encoding='utf-8')
            return 0, 'https://github.com/azumag/docich/issues/1#c', ''
        return 1, '', 'unexpected'


def test_file_creates_one_issue_with_labels(runtime_dir):
    record = sealed_zero(runtime_dir)
    gh = FakeGh()
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'created'
    create = [call for call in gh.calls if call[:2] == ['issue', 'create']]
    assert len(create) == 1
    assert '--label' in create[0] and 'auto-generated' in create[0]
    assert record['fingerprint'] in result['fingerprint']


def test_file_comments_on_the_matching_open_issue(runtime_dir):
    record = sealed_zero(runtime_dir)
    issue = {'number': 7, 'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    gh = FakeGh(issues=[issue], comments=[])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'commented'
    assert result['issue'] == 7
    assert '### 再発' in gh.comment_body


def test_file_does_not_repeat_the_same_occurrence(runtime_dir):
    record = sealed_zero(runtime_dir)
    issue = {'number': 7, 'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    comments = [{'body': f"<!-- hanjuku-month-audit occurrence={record['incident_id']} -->",
                 'createdAt': '2026-11-20T00:00:00Z'}]
    gh = FakeGh(issues=[issue], comments=comments)
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'already_commented'


def test_file_suppresses_same_month_key_in_a_closed_issue(runtime_dir):
    record = sealed_zero(runtime_dir)
    key = audit._month_key(record)
    issue = {'number': 12, 'state': 'CLOSED', 'body': audit.render(record)}
    gh = FakeGh(issues=[issue])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'duplicate_month'
    assert result['issue'] == 12
    assert result['month'] == key[1]
    assert result['first_tick'] == key[2]
    assert not any(call[:2] == ['issue', 'create'] for call in gh.calls)
    assert not any(call[:2] == ['issue', 'comment'] for call in gh.calls)
    searches = [call for call in gh.calls
                if call[:2] == ['issue', 'list'] and '--search' in call]
    assert len(searches) == 1
    assert 'all' in searches[0]
    assert record['fingerprint'] in searches[0]


def test_file_suppresses_same_month_key_in_legacy_issue_json(runtime_dir):
    record = sealed_zero(runtime_dir)
    body = '\n'.join(line for line in audit.render(record).splitlines()
                     if 'hanjuku-month-audit key=' not in line)
    assert 'hanjuku-month-audit key=' not in body
    issue = {'number': 13, 'state': 'CLOSED', 'body': body}
    gh = FakeGh(issues=[issue])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'duplicate_month'
    assert result['issue'] == 13
    assert not any(call[:2] == ['issue', 'create'] for call in gh.calls)


def test_file_still_comments_on_open_issue_with_same_month_key(runtime_dir):
    record = sealed_zero(runtime_dir)
    key = audit._month_key(record)
    body = '\n'.join([
        f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->",
        audit._month_key_marker(key),
    ])
    gh = FakeGh(issues=[{'number': 7, 'state': 'OPEN', 'body': body}], comments=[])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'commented'
    assert result['issue'] == 7
    assert '### 再発' in gh.comment_body


def test_file_does_not_suppress_a_different_first_tick(runtime_dir):
    record = sealed_zero(runtime_dir)
    other = json.loads(json.dumps(record))
    other['month_summary']['first_tick'] += 1
    issue = {'number': 14, 'state': 'CLOSED', 'body': audit.render(other)}
    gh = FakeGh(issues=[issue])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'created'


def test_file_does_not_suppress_a_different_month(runtime_dir):
    record = sealed_zero(runtime_dir)
    other = json.loads(json.dumps(record))
    other['month'] = '1-3'
    other['month_summary']['month'] = '1-3'
    issue = {'number': 15, 'state': 'CLOSED', 'body': audit.render(other)}
    gh = FakeGh(issues=[issue])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=time.time())
    assert result['status'] == 'created'


def test_month_key_match_requires_the_same_fingerprint(runtime_dir):
    record = sealed_zero(runtime_dir)
    other = json.loads(json.dumps(record))
    other['fingerprint'] = '0' * len(record['fingerprint'])
    if other['fingerprint'] == record['fingerprint']:
        other['fingerprint'] = '1' * len(record['fingerprint'])
    assert not audit._body_has_month_key(audit.render(other), audit._month_key(record))


def test_file_respects_comment_cooldown(runtime_dir):
    record = sealed_zero(runtime_dir)
    issue = {'number': 7, 'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    now = time.time()
    # 本文に occurrence マーカーを持つbot自身のコメントだけがcooldownを開始する。
    comments = [{'body': '<!-- hanjuku-month-audit occurrence=other-episode -->',
                 'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 60))}]
    gh = FakeGh(issues=[issue], comments=comments)
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=now)
    assert result['status'] == 'cooldown'


def test_battle_loss_comments_before_the_generic_hour(runtime_dir):
    value = state(10, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'egg_uses': 2, 'ally_hp': 0,
                                          'enemy_hp': 40}, general='バゲット')],
                  now=1000)
    record = audit.load_incidents(runtime_dir)[0]
    issue = {'number': 7,
             'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    now = time.time()
    comments = [{'body': 'hanjuku-month-audit occurrence=earlier-episode',
                 'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                            time.gmtime(now - 1200))}]
    gh = FakeGh(issues=[issue], comments=comments)
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True, now=now)
    assert result['status'] == 'commented'


def test_file_refuses_when_secret_scan_detects(runtime_dir):
    sealed_zero(runtime_dir)
    gh = FakeGh()
    with pytest.raises(audit.AuditError):
        audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: False, now=time.time())
    assert not [call for call in gh.calls if call[:2] == ['issue', 'create']]


def test_file_dry_run_never_calls_gh(runtime_dir):
    sealed_zero(runtime_dir)

    def explode(args):
        raise AssertionError('gh must not run in dry-run')

    result = audit.file_issue(runtime_dir, dry_run=True, gh=explode, scanner=lambda path: True)
    assert result['status'] == 'dry_run'
    assert result['body']


def test_file_min_confidence_filters(runtime_dir):
    sealed_zero(runtime_dir)
    log = runtime_dir / f'{audit.LOG_NAME}.jsonl'
    rows = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines() if line]
    rows[-1]['confidence'] = 'medium'
    rows[-1]['auto_file'] = True
    log.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows) + '\n',
                   encoding='utf-8')
    assert audit.file_issue(runtime_dir, gh=FakeGh(), scanner=lambda path: True)['status'] == 'no_incident'
    assert audit.file_issue(runtime_dir, gh=FakeGh(), scanner=lambda path: True,
                            min_confidence='medium')['status'] == 'created'


def test_watch_once_files_new_and_skips_unchanged(runtime_dir):
    sealed_zero(runtime_dir)
    gh = FakeGh()
    seen = {}
    state_dir = runtime_dir.parent.parent
    results = audit.watch_once(state_dir, gh=gh, scanner=lambda path: True,
                               now=time.time(), seen=seen)
    assert [row['status'] for row in results] == ['created']
    assert audit.watch_once(state_dir, gh=gh, scanner=lambda path: True,
                            now=time.time(), seen=seen) == []


def test_load_incidents_skips_malformed_lines(runtime_dir):
    path = runtime_dir / f'{audit.LOG_NAME}.jsonl'
    path.write_text('{bad\n' + json.dumps({'schema': 1, 'incident_id': 'x'}) + '\n',
                    encoding='utf-8')
    rows = audit.load_incidents(runtime_dir)
    assert [row['incident_id'] for row in rows] == ['x']


@pytest.fixture
def runtime_dir(tmp_path):
    directory = tmp_path / 'runtimes' / 'g1-abcd1234'
    directory.mkdir(parents=True)
    return directory


def test_shrink_singleton_and_after_rows():
    record = {'decisions': {'before': ['x' * audit.MAX_RECORD_BYTES]},
              'after': {'rows': ['y' * audit.MAX_RECORD_BYTES]}}
    result = audit._shrink(record)
    assert result['decisions']['before'] == []
    assert result['after']['rows'] == []
    assert result['truncated'] is True
    assert len(json.dumps(result, ensure_ascii=False).encode('utf-8')) <= audit.MAX_RECORD_BYTES


def test_shrink_oversize_required_payload_fails_closed():
    with pytest.raises(audit.AuditError):
        audit._shrink({'required': 'x' * audit.MAX_RECORD_BYTES})


def test_file_deduplicates_occurrence_in_issue_body(runtime_dir):
    record = sealed_zero(runtime_dir)
    gh = FakeGh(issues=[{'number': 7, 'body': audit.render(record)}])
    result = audit.file_issue(runtime_dir, gh=gh, scanner=lambda path: True)
    assert result['status'] == 'already_commented'
    assert not any(call[:2] == ['issue', 'comment'] for call in gh.calls)


def test_watch_retries_unchanged_log_after_cooldown(runtime_dir):
    record = sealed_zero(runtime_dir)
    now = time.time()
    issue = {'number': 7, 'body': f"<!-- hanjuku-month-audit fingerprint={record['fingerprint']} -->"}
    comments = [{'body': 'hanjuku-month-audit occurrence=earlier-episode',
                 'createdAt': time.strftime(
        '%Y-%m-%dT%H:%M:%SZ', time.gmtime(now - 60))}]
    gh = FakeGh(issues=[issue], comments=comments)
    seen = {}
    state_dir = runtime_dir.parent.parent
    assert audit.watch_once(state_dir, gh=gh, scanner=lambda path: True,
                            now=now, seen=seen)[0]['status'] == 'cooldown'
    assert not seen
    assert audit.watch_once(state_dir, gh=gh, scanner=lambda path: True,
                            now=now + audit.COMMENT_COOLDOWN_SECONDS + 1,
                            seen=seen)[0]['status'] == 'commented'


def test_card_miss_decision_seals_an_auto_file_incident(runtime_dir):
    first = state(1, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1000)
    second = state(1, '1-1', 1)
    sealed = []
    miss = {'schema': 1, 'event': 'decision', 'at': 1001,
            'decision': 'battle_boss_card_missed', 'card': 'ノリウツール',
            'chapter': 1, 'ally': 'ヘルメス', 'enemy': 'ニンフ', 'castle': 'ながはま',
            'screen_kind': 'egg_battle_menu', 'side': 'attack',
            'reason': '携行切り札を開けず攻撃',
            'observed_metric': {
                'cards_left': ['ノリウツール'], 'scrolls': 3, 'cursor': 192,
                'text': 'こうげきたいきゃく', 'empty_egg': False,
                'summon_egg_unavailable': False, 'enemy_summon_observed': True,
                'rearms': 1, 'summon_card_scroll_out': True,
                'summon_card_exhausted_tick': 900,
                'card_flow': {'card': 'ミックミー', 'stage': 'announce',
                              'selection_planned': True},
                'outcome': 'loss',
                'ally_hp_at_open': 70, 'enemy_hp_at_open': 80,
                'ally_hp_at_end': 0, 'enemy_hp_at_end': 30,
                'start_ally_hp': 90, 'start_enemy_hp': 90,
                'card_opened': True, 'card_open_card': 'ノリウツール',
                'card_open_stage': 'list', 'card_open_source': 'summon_menu',
                'critical_survival': {
                    'needed': True, 'needed_now': False, 'needed_observed': True,
                    'ally_critical_hp': False, 'enemy_summon': True, 'boss': True,
                    'behind': True, 'behind_now': False, 'card_hp_unread': False,
                    'card_damage_rescue_needed': False, 'melee_balance': {}},
                'carried_cards': [{
                    'card': 'ノリウツール', 'provenance': ['sortie_record'],
                    'state': 'leftover', 'remaining': True,
                    'usable_in_battle': True}],
                'damage_gate': {
                    'card': 'ノリウツール', 'allowed': True,
                    'role': 'single_card_lethal', 'source': 'evaluation',
                    'ally_hp': 10, 'enemy_hp': 30, 'tick': 990, 'seq': 2},
                'card_flow_opens': [{
                    'card': 'ノリウツール', 'stage': 'list', 'source': 'summon_menu',
                    'tick': 980, 'ally_hp': 70, 'enemy_hp': 80}],
                'card_flow_history': [
                    {'seq': 1, 'tick': 980, 'event': 'open', 'card': 'ノリウツール',
                     'stage': 'list', 'source': 'summon_menu',
                     'ally_hp': 70, 'enemy_hp': 80},
                    {'seq': 2, 'tick': 990, 'event': 'gate_evaluation',
                     'card': 'ノリウツール', 'stage': 'announce', 'allowed': True,
                     'role': 'single_card_lethal', 'ally_hp': 10, 'enemy_hp': 30}],
            }, **IDENTITY}
    audit.observe(runtime_dir, audit.capture(first), second, [miss], now=1001,
                  on_sealed=sealed.append)
    assert len(sealed) == 1
    incident = sealed[0]
    assert incident['kind'] == 'card_miss'
    assert incident['auto_file'] is True
    assert incident['card'] == 'ノリウツール'
    battle = incident['battle_event']
    assert battle['side'] == 'attack'
    assert battle['scrolls'] == 3 and battle['cursor'] == 192
    assert battle['empty_egg'] is False
    assert battle['summon_egg_unavailable'] is False
    assert battle['enemy_summon_observed'] is True
    assert battle['screen_text'] == 'こうげきたいきゃく'
    assert battle['cards_left'] == ['ノリウツール']
    assert battle['card_flow'] == {'card': 'ミックミー', 'stage': 'announce',
                                   'selection_planned': True}
    assert battle['outcome'] == 'loss'
    assert battle['ally_hp_at_open'] == 70 and battle['enemy_hp_at_open'] == 80
    assert battle['ally_hp_at_end'] == 0 and battle['enemy_hp_at_end'] == 30
    assert battle['critical_survival']['needed'] is True
    assert battle['carried_cards'][0]['provenance'] == ['sortie_record']
    assert battle['damage_gate']['role'] == 'single_card_lethal'
    assert [row['event'] for row in battle['card_flow_history']] == [
        'open', 'gate_evaluation']
    # docich#5632: the re-arm state is projected so a first exhaustion, a
    # re-arm wait and a final exhaustion are distinguishable in the issue.
    assert battle['rearms'] == 1
    assert battle['summon_card_scroll_out'] is True
    assert battle['summon_card_exhausted_tick'] == 900
    assert '切り札未使用' in audit._issue_title(incident)
    body = audit.render(incident)
    assert 'ノリウツール' in body and 'card_miss' in body
    assert 'scrolls: 3' in body and 'cursorY: 192' in body
    assert 'card=ミックミー' in body and 'stage=announce' in body
    assert 'selection_planned=true' in body
    assert 'rearms=1' in body and 'scroll_out=true' in body
    assert 'exhausted_tick=900' in body
    assert 'こうげきたいきゃく' in body and 'side: attack' in body
    comment = audit.render_comment(incident)
    assert '再発' in comment
    # The same decision observed again does not seal a second incident.
    audit.observe(runtime_dir, audit.capture(second), state(1, '1-1', 2), [miss],
                  now=1002, on_sealed=sealed.append)
    assert len(sealed) == 1


def test_card_miss_projection_bounds_malformed_diagnostics(runtime_dir):
    first = state(1, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1000)
    second = state(1, '1-1', 1)
    miss = {
        'schema': 1, 'event': 'decision', 'at': 1001,
        'decision': 'battle_boss_card_missed', 'card': 'ノリウツール',
        'chapter': 1, 'ally': 'ヘルメス', 'enemy': 'ニンフ', 'castle': 'ながはま',
        'side': {'unexpected': 'value'}, 'screen_kind': 'egg_battle_menu',
        'reason': '携行切り札を開けず攻撃',
        'observed_metric': {
            'cards_left': 'not-a-list', 'scrolls': True, 'cursor': 225,
            'text': 'x' * 200, 'empty_egg': 'false',
            'summon_egg_unavailable': 1, 'enemy_summon_observed': None,
            'card_flow': 'not-a-dict',
        },
        **IDENTITY,
    }
    sealed = []
    audit.observe(runtime_dir, audit.capture(first), second, [miss], now=1001,
                  on_sealed=sealed.append)
    incident = sealed[0]
    assert incident['confidence'] == 'low'
    assert incident['auto_file'] is False
    assert incident['confidence_reasons'][0].startswith('missing_evidence:')
    battle = incident['battle_event']
    assert battle['side'] is None
    assert battle['cards_left'] is None
    assert battle['scrolls'] is None and battle['cursor'] is None
    assert battle['empty_egg'] is None
    assert battle['summon_egg_unavailable'] is None
    assert battle['enemy_summon_observed'] is None
    assert battle['card_flow'] is None
    assert battle['screen_text'] == 'x' * 96


def test_hp1_card_decision_seals_an_auto_file_incident(runtime_dir):
    # Owner 2026-11-25: a non-boss enemy at HP1 must not spend a card. The
    # live g1342 ミックミー/マフィン case is the regression this alarm watches.
    battle_state = {'ally': 'どうし', 'enemy': 'マフィン', 'castle': None,
                    'side': 'attack', 'ally_hp': 23, 'enemy_soldiers': 1}
    first = state(7, '12-9', 0)
    first['policy']['battle'] = dict(battle_state)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1000)
    second = state(7, '12-9', 1)
    second['policy']['battle'] = dict(battle_state)
    card = {
        'schema': 1, 'event': 'decision', 'at': 1001,
        'decision': 'battle_card', 'card': 'ミックミー', 'chapter': 7,
        'ally_hp': 23, 'enemy': 'マフィン', 'enemy_hp': 1,
        'screen_kind': 'battle', 'reason': '調整チャート既定: 開幕使用',
        'resulting_event': 'card_planned',
        'observed_metric': {'stage': 'battle',
                            'card_damage_gate': {'role': 'single_card_lethal'}},
        **IDENTITY,
    }
    sealed = []
    audit.observe(runtime_dir, audit.capture(first), second, [card], now=1001,
                  on_sealed=sealed.append)
    assert len(sealed) == 1
    incident = sealed[0]
    assert incident['kind'] == 'battle_card_at_hp1'
    assert incident['auto_file'] is True
    assert incident['card'] == 'ミックミー'
    battle = incident['battle_event']
    assert battle['enemy'] == 'マフィン' and battle['enemy_hp'] == 1
    assert battle['ally_hp'] == 23 and battle['enemy_soldiers'] == 1
    assert battle['resulting_event'] == 'card_planned'
    assert battle['damage_role'] == 'single_card_lethal'
    assert 'HP1で切り札' in audit._issue_title(incident)
    body = audit.render(incident)
    assert 'ミックミー' in body and 'battle_card_at_hp1' in body
    assert '敵 1' in body and 'resulting_event' in body
    comment = audit.render_comment(incident)
    assert '再発' in comment and 'ミックミー' in comment
    dry = audit.file_issue(runtime_dir, dry_run=True)
    assert dry['status'] == 'dry_run'
    assert 'HP1で切り札' in dry['title'] and 'ミックミー' in dry['body']
    # The same decision observed again does not seal a second incident.
    audit.observe(runtime_dir, audit.capture(second), state(7, '12-9', 2), [card],
                  now=1002, on_sealed=sealed.append)
    assert len(sealed) == 1


@pytest.mark.parametrize('overrides', [
    {'enemy': 'クイーン'},                 # chapter boss name
    {'castle': 'ボス'},                    # boss castle
    {'enemy_hp': 2},                       # not HP1
    {'decision': 'battle_card_selected'},  # not the planning record
    {'card': None},                        # no card identity
])
def test_hp1_card_alarm_skips_boss_other_hp_and_missing_card(runtime_dir, overrides):
    battle_state = {'ally': 'どうし', 'enemy': 'マフィン', 'castle': None,
                    'side': 'attack', 'ally_hp': 23, 'enemy_soldiers': 1}
    first = state(7, '12-9', 0)
    first['policy']['battle'] = dict(battle_state)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1000)
    second = state(7, '12-9', 1)
    second['policy']['battle'] = dict(battle_state)
    card = {'schema': 1, 'event': 'decision', 'at': 1001,
            'decision': 'battle_card', 'card': 'ミックミー', 'chapter': 7,
            'ally_hp': 23, 'enemy': 'マフィン', 'enemy_hp': 1,
            'reason': 'test', **IDENTITY, **overrides}
    sealed = []
    audit.observe(runtime_dir, audit.capture(first), second, [card], now=1001,
                  on_sealed=sealed.append)
    assert sealed == []


def test_hp1_card_alarm_accepts_a_digit_string_enemy_hp(runtime_dir):
    battle_state = {'ally': 'どうし', 'enemy': 'マフィン', 'castle': None,
                    'side': 'attack', 'ally_hp': 23, 'enemy_soldiers': None}
    first = state(7, '12-9', 0)
    first['policy']['battle'] = dict(battle_state)
    audit.observe(runtime_dir, audit.capture(first), first, [], now=1000)
    card = {'schema': 1, 'event': 'decision', 'at': 1001,
            'decision': 'battle_card', 'card': 'ミックミー', 'chapter': 7,
            'ally_hp': 23, 'enemy': 'マフィン', 'enemy_hp': '1',
            'side': {'unexpected': 'value'}, 'reason': 'x' * 300,
            'observed_metric': {'card_damage_gate': {'role': {'unexpected': 'value'}}},
            **IDENTITY}
    sealed = []
    audit.observe(runtime_dir, audit.capture(first), state(7, '12-9', 1), [card],
                  now=1001, on_sealed=sealed.append)
    assert len(sealed) == 1
    battle = sealed[0]['battle_event']
    assert battle['enemy_hp'] == 1
    assert battle['side'] is None
    assert battle['damage_role'] is None
    assert len(battle['reason']) == 200


def test_boss_battle_starts_are_preserved_in_complete_decision_counts(tmp_path):
    # Issue #5525: a low-frequency decision must survive alongside more than
    # 30 other decision names instead of disappearing from the audit summary.
    current = {
        'chapter': 9, 'boss_name': 'ハデス', 'bosses': ['ボス'],
        'started_at': 1000.0, 'first_tick': 0, 'last_at': 1700.0,
        'last_tick': 400, 'observations': 200, 'max_gap_s': 1.0,
        'bot_version': 'synthetic-v1',
    }
    rows = [{'at': 1000.0 + i, 'decision': f'filler_{i:02d}'}
            for i in range(30) for _ in range(2)]
    rows.append({'at': 1700.0, 'decision': 'battle_start', 'enemy': '別の敵'})
    state_value = _boss_state()
    record = audit._build_boss_incident(str(tmp_path), state_value, state_value,
                                        [], 1700.0, current, rows=rows)
    counts = record['decisions']['counts']
    assert len(counts) == 31
    assert counts['battle_start'] == 1
    assert all(counts[f'filler_{i:02d}'] == 2 for i in range(30))
    assert record['boss_phase']['battle_starts'] == 1
    assert record['sorties']['battle_starts'] == 1
    assert record['battles']['decisions'] == 1


def test_order_start_signal_is_preserved_after_more_than_30_decision_types():
    # Issue #5525: the rare order_start must reach _signals, not just the
    # human-readable count map.
    rows = [{'decision': f'filler_{i:02d}'} for i in range(31) for _ in range(2)]
    rows.append({'decision': 'order_start'})
    counts = audit._decision_counts(rows)
    assert counts['order_start'] == 1
    assert 'order_start_without_launch' in audit._signals({}, counts, 0, 0, 0)


def _ch12_boss_state(tick=0, *, staging_phase='gathering', staging_live=True):
    value = state(12, '1-1', tick)
    normal = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
    home = chart.home_castle(12)
    value['policy']['captured'] = [c for c in normal if c != home]
    value['policy']['boss_cell'] = {'cell': [498, 253], 'chapter': 12, 'tick': 0}
    value['policy']['boss_staging'] = {'chapter': 12, 'phase': staging_phase,
                                       'since': 0, 'started': 0, 'reverts': 0}
    if staging_live:
        value['policy']['world']['sorties'] = {
            'stage-move': {'status': 'en_route', 'general': 'どうし',
                           'source': home, 'target': 'ヘリオポリス',
                           'purpose': 'move', 'tick': tick},
        }
    return value


def test_live_gathering_staging_march_is_boss_preparation():
    mem = _ch12_boss_state(tick=20)['policy']
    assert audit._has_live_boss_staging_move(mem) is True
    mem['boss_staging']['phase'] = 'ready'
    assert audit._has_live_boss_staging_move(mem) is False
    mem['boss_staging']['phase'] = 'gathering'
    mem['world']['sorties']['stage-move']['status'] = 'arrived'
    assert audit._has_live_boss_staging_move(mem) is False


def test_boss_phase_with_live_gathering_staging_march_is_deferred(runtime_dir):
    for index in range(401):
        at = 1000 + index * STEP
        value = _ch12_boss_state(tick=index)
        audit.observe(runtime_dir, audit.capture(value), value, [], now=at)

    assert audit.load_incidents(runtime_dir) == []
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['reported'] is False
    assert saved['boss']['boss_staging_deferred'] is True

    value = _ch12_boss_state(tick=401, staging_live=False)
    audit.observe(runtime_dir, audit.capture(value), value, [], now=1000 + 401 * STEP)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_boss_phase_with_live_boss_attack_sorties_is_deferred_until_they_settle(runtime_dir):
    _run_boss(runtime_dir, live_sortie=True)
    assert audit.load_incidents(runtime_dir) == []
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    assert saved['boss']['reported'] is False
    assert saved['boss']['live_boss_sortie_deferred'] is True

    # Once the boss-targeted orders settle, the already-expired phase is
    # evaluated on the next observation instead of being suppressed forever.
    value = _boss_state(tick=401)
    value['policy']['world']['sorties'] = {
        'boss-en-route': {'status': 'arrived', 'target': 'ボス',
                          'purpose': 'attack', 'tick': 390},
        'boss-unconfirmed': {'status': 'arrived', 'target': 'ボス',
                             'purpose': 'attack', 'tick': 390},
    }
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + 401 * STEP)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_chapter_four_season_king_battle_counts_as_boss_evidence():
    from docich.hanjuku_map_sources import SEASON_KINGS
    king = sorted(SEASON_KINGS)[0]
    rows = [{'decision': 'battle_start', 'enemy': king}]
    assert audit._rows_boss_battle(rows, 4, '四季王') is True
    # Season kings are chapter 4 evidence only; the same name in another
    # chapter's window must not suppress its boss incident.
    assert audit._rows_boss_battle(rows, 9, 'ハデス') is False


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("en_route", True),
        ("launched_unconfirmed", True),
        ("arrived", False),
        ("overdue", False),
        ("cancelled", False),
        ("closed", False),
    ],
)
def test_stuck_march_only_counts_live_march_statuses(status, expected):
    context = {
        "flow": {},
        "world": {
            "garrison": {"S": ["G", "H"]},
            "sorties": {"old": {"status": status, "age_ticks": 3001}},
        },
        "plan": {"orders": {"A:1:M1": "pending"}},
    }

    signals = audit._signals(
        context, {}, confirmed=0, departures=0, battle_count=0,
    )

    assert ("stuck_march" in signals) is expected


@pytest.mark.parametrize(("age_ticks", "expected"), [
    (3000, False), (3001, True), (True, False), ("3001", False), (None, False),
])
def test_stuck_march_keeps_the_existing_age_threshold(age_ticks, expected):
    context = {
        "flow": {},
        "world": {
            "garrison": {"S": ["G", "H"]},
            "sorties": {"live": {"status": "en_route", "age_ticks": age_ticks}},
        },
        "plan": {"orders": {"A:1:M1": "pending"}},
    }

    signals = audit._signals(
        context, {}, confirmed=0, departures=0, battle_count=0,
    )

    assert ("stuck_march" in signals) is expected



def test_a_live_move_wave_does_not_hide_zero_attacks():
    context = {'world': {'captured': ['HOME'], 'sorties': {
        'move': {'status': 'en_route', 'age_ticks': 10, 'purpose': 'move', 'target': 'HOME'},
        'visit': {'status': 'en_route', 'age_ticks': 10, 'target': 'HOME'},
    }}}
    assert audit._live_march_wave(context) is False
    context['world']['sorties']['attack'] = {
        'status': 'en_route', 'age_ticks': 10, 'purpose': 'attack', 'target': 'ENEMY'}
    assert audit._live_march_wave(context) is True


def test_world_summary_prefers_live_marches_over_old_history():
    sorties = {f'old{i}': {'status': 'arrived', 'tick': 0} for i in range(20)}
    sorties['live'] = {'status': 'en_route', 'tick': 0}
    summary = audit._summarize_world({'sorties': sorties}, 10)
    assert 'live' in summary['sorties']


def test_stock_without_an_eligible_card_is_not_a_missed_carry(runtime_dir):
    # owner 2026-11-26: 計画が空のとき自動携行は 卵落 0 の札だけを選ぶ。
    # 卵落 > 0 の札しか無い在庫は「携行できたのに空」ではない。
    value = _cards_state(stock={'イッテツーン': 1, 'フットバース': 2})
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()],
                  now=1000, on_sealed=lambda record: None)
    assert audit.load_incidents(runtime_dir) == []


def test_stock_with_a_safe_card_still_reports_the_empty_kit(runtime_dir):
    value = _cards_state(stock={'イッテツーン': 1, 'フットバース': 2, 'デッドガン': 1})
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()],
                  now=1000, on_sealed=lambda record: None)
    records = audit.load_incidents(runtime_dir)
    assert [r['kind'] for r in records] == ['sortie_without_cards']

def test_a_kit_dropped_by_the_screen_is_not_a_missed_carry(runtime_dir):
    # owner 2026-11-26 (#5510): 選択画面が札の不在を証明して card_dropped で
    # 落とした空キットは「機会損失」ではない。
    value = _cards_state(stock={'ノリウツール': 96}, cards=['ノリウツール'])
    _measured_empty_kit(value)
    dropped = {'decision': 'card_dropped', 'chart_step': 'A:1:M1',
               'dropped': ['ノリウツール'], 'at': 999}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_launch_record(), dropped], now=1000,
                  on_sealed=lambda record: None)
    assert audit.load_incidents(runtime_dir) == []


def test_a_chapter_lifetime_card_drop_does_not_age_into_a_missed_carry(runtime_dir):
    # docich#7093: the month-end audit sees only trailing decision rows, but
    # card_drop itself is chapter-lifetime state.  A drop recorded at departure
    # must still suppress the incident when that row is outside the window.
    value = _cards_state(stock={'ノリウツール': 96}, cards=['ノリウツール'])
    value['policy']['card_drop'] = {'A:1:M1': ['ノリウツール']}
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()],
                  now=1000, on_sealed=lambda record: None)
    assert audit.load_incidents(runtime_dir) == []


def test_an_unexplained_empty_kit_is_still_reported(runtime_dir):
    value = _cards_state(stock={'ノリウツール': 96}, cards=['ノリウツール'])
    _measured_empty_kit(value)
    audit.observe(runtime_dir, audit.capture(value), value, [_launch_record()],
                  now=1000, on_sealed=lambda record: None)
    assert [r['kind'] for r in audit.load_incidents(runtime_dir)] == ['sortie_without_cards']

def test_a_measured_unused_egg_is_evidence_even_with_a_ledger_source():
    # owner 2026-11-26: 台帳値を無効にした結果「卵を使わずに負けた」まで
    # 消えていた。実測フラグが立っていれば卵の機会損失として扱う。
    measured = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 1, 'egg_uses_source': 'ledger',
                'egg_available_unused': True, 'ally_hp': 0, 'enemy_hp': 40},
        general='バゲット'))
    assert measured['kind'] == 'battle_loss_with_resources'
    assert measured['resources'] == ['egg']


def test_a_ledger_value_counts_only_without_an_egg_battle():
    # owner 2026-11-26 (option B) の契約。卵戦に入っていれば台帳だけでは起票しない。
    entered = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'egg_uses': 4, 'egg_uses_source': 'ledger', 'egg_battle': True,
                'ally_hp': 0, 'enemy_hp': 40}, general='キッシュ'))
    assert entered is None

def test_a_carried_card_never_opened_is_still_a_loss_resource():
    # owner 2026-11-26: 選択履歴が無い戦闘でも、携行の実測が残っていれば
    # 「切り札を残して敗北」として起票する。
    record = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'cards_left_unused': ['ミックミー'], 'ally_hp': 0, 'enemy_hp': 40},
        general='バーミセリ'))
    assert record['kind'] == 'battle_loss_with_resources'
    assert record['resources'] == ['card']
    assert record['cards_remaining'] == ['ミックミー']


def test_a_used_card_is_not_a_leftover():
    record = audit._battle_resource_event(_battle_record(
        'battle_result', outcome='loss',
        metric={'cards_left_unused': ['ミックミー'], 'cards_used': ['ミックミー'],
                'ally_hp': 0, 'enemy_hp': 40}, general='バーミセリ'))
    assert record is None


def test_a_filer_spawn_failure_is_reported(monkeypatch):
    # owner 2026-11-26: 子プロセス起動の失敗を握りつぶさず、証拠として残す。
    notes = []
    monkeypatch.delenv('DOCICH_DISABLE_ISSUE_FILER', raising=False)
    monkeypatch.setattr(audit, '_note_filer_problem',
                        lambda runtime, record, reason: notes.append(reason))
    monkeypatch.setattr(audit.subprocess, 'Popen',
                        lambda *a, **kw: (_ for _ in ()).throw(OSError('boom')))
    record = {'incident_id': 'inc-1', 'kind': 'card_miss', 'auto_file': True}
    assert audit.spawn_issue_filer('/tmp/unused-runtime', record) is False
    assert notes == ['spawn_failed']

def test_a_measured_unused_egg_loss_is_sealed_and_autofiled(runtime_dir):
    # owner 2026-11-26: 台帳ソースでも実測フラグがあれば封緘・自動起票される。
    value = state(10, '1-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'egg_uses': 1, 'egg_uses_source': 'ledger',
                                          'egg_available_unused': True,
                                          'ally_hp': 0, 'enemy_hp': 40},
                                  general='セミヨン')],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'battle_loss_with_resources'
    assert records[0]['battle_event']['resources'] == ['egg']
    assert records[0]['auto_file'] is True


def test_a_proven_unused_egg_is_filed_despite_unconfirmed_card_signature(runtime_dir):
    # チキータ戦の形: 卵未使用の戦闘内証拠があるのに、卵落とし札の使用確認が
    # 署名限界だっただけで medium へ落ち、既定閾値の Issue 発行から漏れていた。
    value = state(8, '19-3', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'egg_uses': 1, 'egg_uses_source': 'ledger',
                                          'egg_available_unused': True,
                                          'cards_selected': ['ミックミー', 'ミックミー'],
                                          'cards_used': [],
                                          'cards_unclassified': ['ミックミー'],
                                          'ally_hp': 0, 'enemy_hp': 74},
                                  general='ヘパイストス')],
                  now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['kind'] == 'battle_loss_with_resources'
    assert incident['battle_event']['resources'] == ['egg', 'card']
    assert incident['confidence'] == 'high'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature_card_only']
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'created'


def test_a_raw_ledger_egg_with_only_unconfirmed_cards_stays_unfiled(runtime_dir):
    # ``egg_available_unused`` / 白行の無い台帳の正数だけでは、従来どおり
    # 検知限界として medium に留め、未確認札だけの敗北を高確度扱いしない。
    value = state(8, '19-3', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'egg_uses': 1, 'egg_uses_source': 'ledger',
                                          'cards_selected': ['ミックミー'],
                                          'cards_used': [],
                                          'ally_hp': 0, 'enemy_hp': 74},
                                  general='ヘパイストス')],
                  now=1000)
    incident = audit.load_incidents(runtime_dir)[0]
    assert incident['confidence'] == 'medium'
    assert incident['confidence_reasons'] == ['cards_unconfirmed_signature']
    assert audit.file_issue(runtime_dir, gh=FakeGh(),
                            scanner=lambda path: True)['status'] == 'no_incident'


def test_a_carried_card_never_opened_is_sealed_and_autofiled(runtime_dir):
    # owner 2026-11-26: カード一覧を開かない敗北も、携行の実測から封緘される。
    value = state(10, '1-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_battle_record('battle_result', outcome='loss',
                                  metric={'cards_left_unused': ['ミックミー'],
                                          'cards_used': [], 'ally_hp': 0,
                                          'enemy_hp': 40},
                                  general='クランベリー')],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['kind'] == 'battle_loss_with_resources'
    assert records[0]['battle_event']['resources'] == ['card']
    assert records[0]['battle_event']['cards_remaining'] == ['ミックミー']
    assert records[0]['auto_file'] is True



def test_camp_returned_general_stale_status_tick_does_not_age_a_new_camp(runtime_dir):
    # #5792: departed からの新規野営では entry.first_tick が現在観測へ進む。
    # camp_status_seen に残った古い episode の tick を2回目観測で適用しない。
    watch = {'chapter': 10, 'month': '1-1', 'generals': {}, 'departed': ['カシュー']}
    audit_state = {'camp_watch': watch}
    first = _camp_state('1-1', 1000, 1110, first_tick=850)
    audit._track_camp_abandon(runtime_dir, audit_state, first, 1110)
    entry = watch['generals']['カシュー']
    assert entry['months'] == 1
    assert entry['first_tick'] == 1110

    second = _camp_state('1-1', 1000, 1120, first_tick=850)
    audit._track_camp_abandon(runtime_dir, audit_state, second, 1120)
    assert watch['generals']['カシュー']['months'] == 1
    assert audit.load_incidents(runtime_dir) == []


def test_summarize_flow_preserves_recall_boss_move_identity_fields():
    flow = {
        'recall': {'stage': 'to_camp', 'general': 'ヴィーナス', 'goal': 'ボス城',
                   'tick': 123, 'requested_tick': 120, 'target': [12, 34],
                   'camp': [12, 34], 'steps': 2},
        'recall_verification': {'status': 'sent', 'general': 'ヴィーナス',
                                'goal': 'ボス城', 'target': [12, 34],
                                'tick': 123, 'attempts': 1},
        'boss_move': {'stage': 'dest', 'status': 'moving', 'general': 'リーキ',
                      'target': [56, 78], 'tick': 124, 'attempts': 3},
        'camp_recheck': {'stage': 'recheck_roster_open', 'general': 'リーキ',
                         'target': [56, 78], 'tick': 124, 'recheck_tick': 122,
                         'steps': 1},
    }
    summary = audit._summarize_flow(flow)
    assert summary['recall']['general'] == 'ヴィーナス'
    assert summary['recall']['goal'] == 'ボス城'
    assert summary['recall']['tick'] == 123
    assert summary['recall']['target'] == [12, 34]
    assert summary['recall']['camp'] == [12, 34]
    assert summary['recall_verification'] == {
        'status': 'sent', 'general': 'ヴィーナス', 'goal': 'ボス城',
        'target': [12, 34], 'tick': 123, 'attempts': 1}
    assert summary['boss_move']['general'] == 'リーキ'
    assert summary['boss_move']['target'] == [56, 78]
    assert summary['boss_move']['tick'] == 124
    assert summary['camp_recheck']['general'] == 'リーキ'
    assert summary['camp_recheck']['target'] == [56, 78]
    assert summary['camp_recheck']['tick'] == 124
    assert summary['camp_recheck']['recheck_tick'] == 122


@pytest.mark.parametrize('phase,decision', [
    ('battle', 'battle_card_selected'),
    ('battle', 'battle_survival_select'),
    ('battle_intro', 'starter_navigation'),
    ('battle_intro', 'prompt'),
    ('battle_intro', 'event_text_advance'),
    ('battle_intro', 'unknown_hold_advance'),
    ('battle_intro', 'chapter_end_save_accept'),
])
def test_blind_a_streak_resets_at_a_reviewed_decision(runtime_dir, phase, decision):
    # #5870/#5855: a cursor/list/prompt owner can press A while the frame is
    # still classified unknown/text. That intentional A breaks the blind run.
    for index in range(5):
        value = _blind_state('unknown', phase, 10 + index)
        rows = [{'decision': decision, 'at': 1000.0 + index * 2}] if index == 2 else []
        audit.observe(runtime_dir, audit.capture(value), value, rows,
                      now=1000.0 + index * 2, actions=_A)
    assert _blind_kinds(runtime_dir) == []


def test_blind_a_held_frames_do_not_bridge_the_gap(runtime_dir):
    # #5870: empty action plans must not keep a single A alive long enough to
    # merge another isolated A more than BLIND_A_GAP_SECONDS later.
    for at, actions in ((1000.0, _A), (1010.0, []), (1031.0, _A),
                        (1040.0, []), (1062.0, _A)):
        value = _blind_state('unknown', 'battle', int(at))
        audit.observe(runtime_dir, audit.capture(value), value, [],
                      now=at, actions=actions)
    assert _blind_kinds(runtime_dir) == []


def _semantic_stall_record(text='よろしいでっか?', phase='event', screen='text'):
    return {'decision': 'semantic_stall_observed', 'screen': screen, 'phase': phase,
            'observed_metric': {'observations': 40, 'limit': 40, 'text': text,
                                'menu_rows': []},
            'reason': '同一の画面種別・文言・メニュー行・phaseが連続して観測されたため、操作を変えず停滞を記録する',
            'at': 1000}


def test_semantic_stall_is_recorded_and_titled(runtime_dir):
    value = state(2, '2-1', 0)
    seen = []
    audit.observe(runtime_dir, audit.capture(value), value, [_semantic_stall_record()],
                  now=1000, on_sealed=seen.append)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'semantic_stall'
    assert record['auto_file'] is True
    assert record['confidence'] == 'high'
    assert record['semantic_stall']['text'] == 'よろしいでっか?'
    assert record['semantic_stall']['screen'] == 'text'
    title = audit._issue_title(record)
    assert '同一画面が停滞' in title
    assert 'ch2' in title
    assert '### 同一画面の停滞' in audit.render(record)


def test_semantic_stall_is_reported_once_per_episode(runtime_dir):
    value = state(2, '2-1', 0)
    record = _semantic_stall_record()
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1100)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_semantic_stall_recurrence_after_cooldown_files_again(runtime_dir):
    value = state(2, '2-1', 0)
    record = _semantic_stall_record()
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [record],
                  now=1000 + audit.SEMANTIC_STALL_ISSUE_COOLDOWN_SECONDS + 1)
    assert len(audit.load_incidents(runtime_dir)) == 2


def test_other_decisions_do_not_file_semantic_stall(runtime_dir):
    value = state(2, '2-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value, [_kikan_record()], now=1000)
    assert not any(row.get('kind') == 'semantic_stall'
                   for row in audit.load_incidents(runtime_dir))


def _no_input_fallback_record(phase='field', screen='world_map', digest='ab12'):
    return {'decision': 'no_input_fallback', 'screen': screen, 'phase': phase,
            'observed_metric': {'frozen_observations': 101, 'frame_sha256': digest + 'cd34'},
            'reason': '同一画面で入力0件の観測が上限を超えたため、フェーズ別の既定入力で保留を解消する',
            'at': 1000}


def test_no_input_fallback_is_recorded_and_titled(runtime_dir):
    value = state(1, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value, [_no_input_fallback_record()],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['kind'] == 'no_input_fallback'
    assert record['auto_file'] is True
    assert record['no_input_fallback']['screen'] == 'world_map'
    title = audit._issue_title(record)
    assert '無入力停滞' in title
    assert 'ch1' in title
    assert '### 無入力のフォールバック' in audit.render(record)


def test_no_input_fallback_is_reported_once_per_episode(runtime_dir):
    value = state(1, '1-1', 0)
    record = _no_input_fallback_record()
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1100)
    assert len(audit.load_incidents(runtime_dir)) == 1


def test_no_input_fallback_different_frame_is_a_new_episode(runtime_dir):
    value = state(1, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_no_input_fallback_record(digest='aa00')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_no_input_fallback_record(digest='bb11')], now=1100)
    assert len(audit.load_incidents(runtime_dir)) == 2


def _recorded_no_input(root, name, phase='field', screen='text'):
    directory = root / name
    directory.mkdir(parents=True)
    value = state(1, '1-1', 0)
    audit.observe(directory, audit.capture(value), value,
                  [_no_input_fallback_record(phase=phase, screen=screen)], now=1000)
    return audit.load_incidents(directory)[0]


def test_no_input_fallback_recurrence_comment_names_the_screen(tmp_path):
    record = _recorded_no_input(tmp_path, 'field-text')
    assert '- 画面: text / phase field / 無入力 101回' in audit.render_comment(record)

def _card_miss_confidence_battle(history):
    return {
        'outcome': 'loss',
        'ally_hp_at_end': 0, 'enemy_hp_at_end': 30,
        'card_opened': False,
        'enemy_summon_observed': True,
        'critical_survival': {'needed': True, 'enemy_summon': True,
                              'boss': True, 'behind': True,
                              'needed_observed': True},
        'carried_cards': [{'card': 'ミックミー', 'provenance': ['sortie_record'],
                           'state': 'leftover', 'remaining': True,
                           'usable_in_battle': True}],
        'damage_gate': {'allowed': True, 'role': 'damage_not_a_kill'},
        'card_flow_history': history,
    }


def test_card_miss_with_unclassified_use_is_not_high_confidence():
    # docich#6366: 使用告知が未校正なら消費可否は不明であり、
    # 「開かずに攻撃した」高確度Issueにはしない。
    battle = _card_miss_confidence_battle([
        {'event': 'select', 'card': 'ミックミー'},
        {'event': 'use_unclassified', 'card': 'ミックミー'},
    ])
    assert audit._card_miss_confidence('ミックミー', battle) == (
        'medium', ['card_use_unclassified'])


def test_card_miss_without_unclassified_use_stays_high_confidence():
    battle = _card_miss_confidence_battle([
        {'event': 'gate_evaluation', 'card': 'ミックミー'},
    ])
    assert audit._card_miss_confidence('ミックミー', battle) == (
        'high', ['loss_with_allowed_card_and_survival_need'])


def test_boss_entry_measured_unavailable_egg_row_is_not_demanded(runtime_dir):
    # docich#6703: the entry-time ledger can still carry a positive egg count
    # while the actual boss battle menu measures the egg row unavailable.
    # That menu measurement is contrary battle evidence, so the resource-loss
    # audit must not demand an egg-use receipt the menu could not produce.
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    unavailable = {'decision': 'egg_row_unavailable', 'chart_step': 'A:1:boss',
                   'at': 1030.0, 'general': 'アテナ',
                   'observed_metric': {'castle': 'ボス', 'egg_row': 'unavailable'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), unavailable], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    assert _boss_kinds(runtime_dir) == []


def test_boss_entry_unavailable_egg_does_not_close_a_confirmed_card_window(runtime_dir):
    value = _confirmed_card_boss_state(state(5, '3-4', 10))
    value['policy']['egg_uses'] = {'アテナ': 4}
    unavailable = {'decision': 'egg_row_unavailable', 'chart_step': 'A:1:boss',
                   'at': 1030.0, 'general': 'アテナ',
                   'observed_metric': {'castle': 'ボス', 'egg_row': 'unavailable'}}
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_boss_entry('アテナ'), unavailable], now=1031)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1031 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    assert records[0]['battle_event']['resources'] == ['card']


def test_ch11_hero_home_guard_wait_downgrades_zero_month(runtime_dir):
    home = chart.home_castle(11)
    world = {'garrison': {home: [chart.HERO, 'g1']}, 'sorties': {},
             'launched_orders': {}, 'gold': 10}
    old = run_month(runtime_dir, 11, '62-9', 1000, 100, world=world)
    boundary(runtime_dir, old, state(11, '62-10', 200, launches=0, world=world), 1200)
    old = run_month(runtime_dir, 11, '62-10', 1200, 100, launches=0, world=world)
    boundary(runtime_dir, old, state(11, '62-11', 400, launches=0, world=world), 1380)
    record = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())['pending']['incident']
    assert record['kind'] == 'zero_unverified'
    assert record['confidence'] == 'medium'
    assert 'hero_home_guard_wait' in record['confidence_reasons']
    assert record['auto_file'] is False


def test_progress_stall_incident_is_not_auto_filed_during_hero_home_guard_wait(runtime_dir):
    home = chart.home_castle(11)
    mem = {
        'chapter': 11, 'month': '62-9', 'tick': 100, 'captured': [],
        'world': {'garrison': {home: [chart.HERO, 'g1']}, 'sorties': {}},
        'plan': {'orders': {}, 'chart_plan': {}}, 'tally': {},
    }
    after = {'phase': 'field', 'bot_version': 'synthetic-v1'}
    record = audit._progress_stall_incident(
        runtime_dir, mem, after, (11, 0, None), 1800.0, 2000.0)
    assert record['auto_file'] is False
    assert record['hero_guard']['waiting'] is True
    assert 'hero_home_guard_wait' in record['confidence_reasons']

    mem['world']['garrison'][home] = [chart.HERO, 'g1', 'g2', 'g3']
    record = audit._progress_stall_incident(
        runtime_dir, mem, after, (11, 0, None), 1800.0, 2000.0)
    assert record['auto_file'] is True
    assert record['hero_guard']['waiting'] is False


def _boss_battle_row(decision, *, enemy=None, general='アテナ', step='A:1:boss', at=1030.0):
    return {'decision': decision, 'general': general, 'chart_step': step, 'at': at,
            'enemy': enemy, 'observed_metric': {}, 'reason': 'battle'}


def test_boss_entry_panel_unread_files_separate_kind(runtime_dir):
    # docich#7584: 戦闘の決定行はあるのに敵名が一度も読めない窓は、資源温存の
    # 判断ミスではなくパネル未読として別シグネチャで起票する。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    rows = [_boss_entry('アテナ'),
            _boss_battle_row('battle_start', enemy=None, at=1010.0),
            _boss_battle_row('battle_result', enemy=None, at=1050.0)]
    audit.observe(runtime_dir, audit.capture(value), value, rows, now=1051)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1051 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    kinds = [r['kind'] for r in audit.load_incidents(runtime_dir)]
    assert kinds == ['boss_entry_panel_unread']
    record = audit.load_incidents(runtime_dir)[0]
    event = record['battle_event']
    assert event['battle_rows'] == 2
    assert event['panel_read'] is False
    assert 'パネル未読' in event['reason']
    title = audit._issue_title(record)
    assert 'ボス戦の画面を読めず終了' in title and 'アテナ' in title
    rendered = audit.render(record)
    assert '敵名・HP・メニュー測定は一度も読めず' in rendered


def test_boss_entry_readable_panel_stays_resource_unused(runtime_dir):
    # 敵名が一度でも読めた窓は従来どおり資源未使用として起票する。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    rows = [_boss_entry('アテナ'),
            _boss_battle_row('battle_start', enemy='ボス', at=1010.0),
            _boss_battle_row('battle_result', enemy=None, at=1050.0)]
    audit.observe(runtime_dir, audit.capture(value), value, rows, now=1051)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1051 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    records = [r for r in audit.load_incidents(runtime_dir)
               if r.get('kind') == 'boss_entry_eggs_unused']
    assert len(records) == 1
    event = records[0]['battle_event']
    assert event['battle_rows'] == 2
    assert event['panel_read'] is True
    assert not [r for r in audit.load_incidents(runtime_dir)
                if r.get('kind') == 'boss_entry_panel_unread']


def test_boss_entry_without_battle_rows_stays_resource_unused(runtime_dir):
    # 戦闘行がゼロの窓（戦闘へ進めなかった側の問題）は従来シグネチャのまま。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    audit.observe(runtime_dir, audit.capture(value), value, [_boss_entry('アテナ')], now=1000)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1000 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 30)
    kinds = [r['kind'] for r in audit.load_incidents(runtime_dir)]
    assert kinds == ['boss_entry_eggs_unused']
    event = audit.load_incidents(runtime_dir)[0]['battle_event']
    assert event['battle_rows'] == 0
    assert event['panel_read'] is False


def test_boss_entry_battle_rows_of_other_general_do_not_count(runtime_dir):
    # 別将軍の戦闘行はこの窓のパネル证据にしない。
    value = state(5, '3-4', 10)
    value['policy']['egg_uses'] = {'アテナ': 4}
    rows = [_boss_entry('アテナ'),
            _boss_battle_row('battle_start', enemy=None, general='ブカティーニ', at=1010.0)]
    audit.observe(runtime_dir, audit.capture(value), value, rows, now=1051)
    audit.observe(runtime_dir, audit.capture(value), value, [],
                  now=1051 + audit.BOSS_ENTRY_EGG_WINDOW_SECONDS + 5)
    kinds = [r['kind'] for r in audit.load_incidents(runtime_dir)]
    assert kinds == ['boss_entry_eggs_unused']
    assert audit.load_incidents(runtime_dir)[0]['battle_event']['battle_rows'] == 0


def test_close_keeps_the_closed_months_measurements(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100)
    boundary(runtime_dir, old, state(1, '1-2', 200), 1200)
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    summary = saved['last_close'].get('summary')
    assert summary is not None
    assert summary['month'] == '1-1'
    assert summary['observations'] >= 100
    assert summary['duration_s'] > 100


def test_an_incident_in_the_newborn_month_carries_the_closed_month(runtime_dir):
    old = run_month(runtime_dir, 1, '1-1', 1000, 100, launches=1, launch_at=40)
    boundary(runtime_dir, old, state(1, '1-2', 200, launches=1), 1200)
    # The newborn month has barely opened: the filing must still expose the
    # month the evidence is actually about.
    mem = state(1, '1-2', 210)['policy']
    saved = json.loads((runtime_dir / audit.AUDIT_FILE).read_text())
    previous = audit._closed_month_summary(saved, '1-2')
    assert previous is not None and previous['month'] == '1-1'
    assert previous['observations'] >= 100
    # Not adjacent: a stale close never attaches.
    assert audit._closed_month_summary(saved, '1-4') is None


def test_the_render_names_the_previous_month_when_present(runtime_dir):
    record = {
        'kind': 'camp_abandoned', 'confidence': 'high', 'chapter': 11, 'month': '12-5',
        'month_summary': {'chapter': 11, 'month': '12-5', 'observations': 1,
                          'duration_s': 0.0, 'max_gap_s': 0.0},
        'previous_month_summary': {'chapter': 11, 'month': '12-4', 'observations': 900,
                                   'duration_s': 1350.0, 'max_gap_s': 4.0},
        'signals': [], 'sorties': {}, 'decisions': {'counts': {}},
        'camp_event': {'kind': 'camp_abandoned'},
        'evidence': {'identity': {}, 'bot_version': 'v1'},
    }
    body = audit.render(record)
    month_line = body.index('- 月: ')
    previous_line = body.index('- 前月: ')
    assert previous_line > month_line
    assert '12-4' in body and '観測 900回' in body


def test_unclassified_camp_screen_evidence_is_projected():
    # docich#8513: recall.py records the unclassified dome screen as
    # screen/text in the metric; the audit must not show 不明 when the
    # journal already carries the answer.
    row = audit._camp_event(_camp_record(
        'camp_group_screen', event='unclassified_screen_closed', reason='未分類',
        metric={'camp': [140, 120], 'screen': 'unknown', 'text': 'テスト文言サンプル'}))
    assert row['screen'] == 'unknown'
    assert row['screen_text'] == 'テスト文言サンプル'
    # screen_kind/screen_text 形状も従来どおり読む
    row2 = audit._camp_event(_camp_record(
        'camp_group_screen', event='unclassified_screen_closed', reason='未分類',
        metric={'camp': [140, 120], 'screen_kind': 'battle_menu', 'screen_text': '別文言'}))
    assert row2['screen'] == 'battle_menu'
    assert row2['screen_text'] == '別文言'


def test_unclassified_camp_render_shows_kind_and_text(runtime_dir):
    value = state(9, '1-1', 0)
    audit.observe(runtime_dir, audit.capture(value), value,
                  [_camp_record('camp_group_screen',
                                event='unclassified_screen_closed',
                                reason='ドーム型の野営で決定した後が実測済みのメニューでないため、画面を記録してBで閉じる',
                                metric={'camp': [140, 120], 'screen': 'unknown',
                                        'text': 'ドーム内の未測文言'})],
                  now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    assert record['camp_event']['screen'] == 'unknown'
    assert record['camp_event']['screen_text'] == 'ドーム内の未測文言'
    rendered = audit.render(record)
    assert 'kind `unknown`' in rendered
    assert 'ドーム内の未測文言' in rendered


def test_silence_visuals_are_rendered_in_the_issue_table(runtime_dir):
    # docich#8514-class: an input-silence snapshot on an unknown screen must
    # carry the frame evidence into the issue so a dark transition and an
    # unrecognized lit screen are told apart without VM frame access.
    _run_boss(runtime_dir)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    record = records[0]
    before = record.setdefault('decisions', {}).setdefault('before', [])
    before.append({
        'at': 1000.0, 'decision': 'input_silence_owner_snapshot',
        'reason': '連続する無入力観測が閾値を超えたため、bounded wait のどの owner が待ちを所有しているかを記録する',
        'observed_metric': {'dark25': 0.97, 'lit150': 0.0, 'frame_sha256_12': 'ab12cd34ef56'},
    })
    text = audit.render(record)
    assert 'dark=0.97' in text
    assert 'lit=0.0' in text
    assert 'frame=ab12cd34ef56' in text


def test_silence_visual_compact_unit():
    row = {'decision': 'input_silence_owner_snapshot', 'reason': 'r',
           'observed_metric': {'dark25': 0.12, 'lit150': 0.44, 'frame_sha256_12': 'ab12cd34ef56'}}
    text = audit._reason_with_metric(row)
    assert 'visual<' in text and 'dark=0.12' in text and 'lit=0.44' in text
    # 他の決定種や視覚指標なしのスナップショットは従来どおり
    other = {'decision': 'input_silence_owner_snapshot', 'reason': 'r',
             'observed_metric': {'threshold': 60}}
    assert audit._reason_with_metric(other) == 'r'
    unrelated = {'decision': 'no_input_fallback', 'reason': 'r',
                 'observed_metric': {'dark25': 0.9}}
    assert audit._reason_with_metric(unrelated) == 'r'
    # 範囲外の値は落とす
    dirty = {'decision': 'input_silence_owner_snapshot', 'reason': 'r',
             'observed_metric': {'dark25': 1.5, 'lit150': -1, 'frame_sha256_12': 'not-hex!'}}
    assert audit._reason_with_metric(dirty) == 'r'


def test_bounded_conversion_preserves_silence_visuals():
    rows = [{'at': 1.0, 'decision': 'input_silence_owner_snapshot',
             'reason': 'r',
             'observed_metric': {'dark25': 0.5, 'lit150': 0.1,
                                 'frame_sha256_12': 'ab12cd34ef56',
                                 'owners': {'battle': True}, 'threshold': 60}}]
    out = audit._decision_rows(rows, 10)
    assert len(out) == 1
    metric = out[0].get('observed_metric')
    assert metric == {'dark25': 0.5, 'lit150': 0.1, 'frame_sha256_12': 'ab12cd34ef56'}
    assert 'owners' not in (metric or {})


def test_semantic_stall_render_shows_input_tally(runtime_dir):
    value = state(2, '2-1', 0)
    record = _semantic_stall_record()
    record['observed_metric']['observations_with_input'] = 33
    audit.observe(runtime_dir, audit.capture(value), value, [record], now=1000)
    records = audit.load_incidents(runtime_dir)
    assert len(records) == 1
    assert records[0]['semantic_stall']['observations_with_input'] == 33
    rendered = audit.render(records[0])
    assert 'うち入力計画あり: 33回' in rendered
