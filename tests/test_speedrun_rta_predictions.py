"""RTA wager of the speedrun corner. No real Twitch calls, tokens or game runs."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from docich import hanjuku_prediction_api as api  # noqa: E402
from docich import prediction_leaderboard as leaderboard  # noqa: E402
from docich.game_switch import atomic_write_json  # noqa: E402
from docich.hanjuku_speedrun.rta import predictions as p  # noqa: E402
from docich.hanjuku_speedrun.rta import store  # noqa: E402
from docich.hanjuku_speedrun.rta import timer as timer_mod  # noqa: E402

RID = 'g1-abcdef'
RID2 = 'g2-abcdef'
T0 = 1_000_000.0  # seconds


def ms(seconds):
    return int(seconds * 1000)


class FakeHelix:
    def __init__(self):
        self.rows = []
        self.calls = []
        self.failure = None          # raised by GET and PATCH
        self.patch_failure = None    # raised by PATCH only
        self.create_error = None     # raised by POST before the row exists
        self.after_create = None     # raised by POST after the row exists
        self.on_list = None
        self.on_create = None
        self.bets = None             # users per outcome of new rows

    def list(self, prediction_id=None):
        self.calls.append(('GET', prediction_id))
        if self.failure:
            raise self.failure
        if self.on_list:
            self.on_list()
        return copy.deepcopy([r for r in self.rows
                              if not prediction_id or r['id'] == prediction_id])

    def create(self, title, outcomes, window):
        self.calls.append(('POST', title, tuple(outcomes), window))
        if self.on_create:
            self.on_create()
        if self.create_error:
            raise self.create_error
        row = {'id': f'prediction-{len(self.rows)}', 'title': title, 'status': 'ACTIVE',
               'outcomes': [{'id': f'outcome-{i}', 'title': name}
                            for i, name in enumerate(outcomes)]}
        for index, users in enumerate(self.bets or []):
            outcome = row['outcomes'][index]
            outcome.update(users=users, channel_points=100 * users)
            if users:
                outcome['top_predictors'] = [{
                    'user_id': f'u{index}', 'user_login': f'viewer{index}',
                    'user_name': f'viewer{index}', 'channel_points_used': 100 * users,
                    'channel_points_won': None}]
        self.rows.append(row)
        if self.after_create:
            raise self.after_create
        return [copy.deepcopy(row)]

    def end(self, prediction_id, status, outcome_id=None):
        self.calls.append(('PATCH', status, outcome_id))
        if self.failure:
            raise self.failure
        if self.patch_failure:
            raise self.patch_failure
        row = next(r for r in self.rows if r['id'] == prediction_id)
        row['status'] = status
        if outcome_id is not None:
            row['winning_outcome_id'] = outcome_id
        if status == 'RESOLVED':
            for outcome in row['outcomes']:
                for predictor in outcome.get('top_predictors', []):
                    won = 200 if outcome['id'] == outcome_id else 0
                    predictor['channel_points_won'] = won
        return [copy.deepcopy(row)]

    def posts(self):
        return [c for c in self.calls if c[0] == 'POST']

    def patches(self):
        return [c for c in self.calls if c[0] == 'PATCH']


class Env:
    def __init__(self, tmp_path):
        self.root = tmp_path / 'run'
        self.root.mkdir()
        self.g = SimpleNamespace(state_dir=self.root)
        self.data = self.root / 'speedrun' / 'hanjuku-speedrun'
        self.remote = FakeHelix()
        self.factory_calls = 0
        self.timer = None
        self.records = timer_mod.default_records()

    # fixtures ---------------------------------------------------------
    def canonical(self, runtime_id=RID, game=p.GAME, **extra):
        atomic_write_json(self.root / 'game_switch.json', {
            'phase': 'ready', 'active': {'game': game, 'runtime_id': runtime_id}, **extra})

    def write_timer(self, timer=None):
        if timer is not None:
            self.timer = timer
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / store.TIMER_FILE).write_text(json.dumps(self.timer), encoding='utf-8')

    def start(self, at=T0, runtime_id=RID, *, pb_total=None, number=None):
        records = timer_mod.default_records()
        if pb_total is not None:
            records['pb'] = {'attempt_id': 'a0001-g0-old', 'total_ms': pb_total}
        base = timer_mod.new_timer(runtime_id, records, ms(at))
        timer, records = timer_mod.start_attempt(base, records, ms(at), attempt_no=number)
        timer['env'] = 'soren'
        self.records = records
        self.canonical(runtime_id)
        self.write_timer(timer)
        return timer

    def beat(self, at):
        self.write_timer(timer_mod.heartbeat(self.timer, ms(at)))

    def split(self, at, end_index=0):
        timer, self.records = timer_mod.confirm_split(
            self.timer, self.records, ms(at), end_index, 'test')
        self.write_timer(timer)

    def finished(self, at, *, eligible=True):
        if eligible:
            self.split(at - 1, 9)
        timer, self.records = timer_mod.finish(self.timer, self.records, ms(at))
        self.write_timer(timer)
        return timer

    def dnf(self, at, terminal='game_over'):
        timer, self.records = timer_mod.finish_or_dnf(
            self.timer, self.records, ms(at), terminal)
        self.write_timer(timer)
        return timer

    def history(self, *rows):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / store.ATTEMPTS_FILE).write_text(
            ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def replaced_by_pending(self, at, *, reason=None):
        """A newer runtime overwrote timer.json without starting an attempt."""
        timer = timer_mod.new_timer(RID2, self.records, ms(at))
        if reason:
            timer['reason'] = reason
        self.canonical(RID2)
        self.write_timer(timer)

    # drive ------------------------------------------------------------
    def factory(self, _g):
        self.factory_calls += 1
        return self.remote, None

    def tick(self, at=T0):
        return p.tick(self.g, now=at, client_factory=self.factory)

    def state(self):
        return json.loads((self.root / p.FILE).read_text(encoding='utf-8'))

    def row(self):
        return self.state()['round']

    def board(self):
        path = self.root / leaderboard.FILE
        return list(leaderboard.load(path)['rounds'].values()) if path.exists() else []


@pytest.fixture(autouse=True)
def _no_speedrun_env(monkeypatch):
    monkeypatch.delenv(store.DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(store.ENVIRONMENT_ENV, raising=False)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# A. creation ----------------------------------------------------------------


def test_first_attempt_asks_whether_it_finishes(env):
    env.start()
    assert env.tick()['mode'] == 'active'
    [(_, title, outcomes, window)] = env.remote.posts()
    assert re.fullmatch('半熟RTA：今回完走できる？ #[0-9a-f]{12}', title)
    assert outcomes == ('完走する！', 'DNF（敗北・停滞）')
    assert window == 600
    assert env.row()['kind'] == 'first'


def test_attempt_with_a_pb_asks_about_a_new_pb(env):
    env.start(pb_total=1_000_000)
    env.tick()
    [(_, title, outcomes, _window)] = env.remote.posts()
    assert re.fullmatch('半熟RTA：PB更新できる？ #[0-9a-f]{12}', title)
    assert outcomes == ('PB更新！', '完走（PB届かず）', 'DNF（敗北・停滞）')


def test_titles_and_outcomes_fit_twitch_limits():
    for kind, (_title, outcomes) in p.KINDS.items():
        assert len(p._title(kind, 'f' * 12)) <= 45
        assert all(len(outcome) <= 25 for outcome in outcomes)


def test_default_client_is_the_shared_configured_client():
    assert p.tick.__kwdefaults__['client_factory'] is api.configured_client


@pytest.mark.parametrize('reason', ['disabled', 'explore', 'unconfigured', 'incompatible_soren'])
def test_unavailable_twitch_never_posts(env, reason):
    env.start()
    assert p.tick(env.g, now=T0, client_factory=lambda _g: (None, reason))['mode'] == reason
    assert env.remote.calls == []


def test_only_its_own_pause_file_stops_creation(env):
    env.start()
    for other in ('hanjuku_predictions.paused', 'hanjuku_speedrun_predictions.paused'):
        (env.root / other).touch()
    (env.root / p.PAUSE_FILE).touch()
    assert env.tick()['mode'] == 'paused'
    assert env.remote.posts() == []
    (env.root / p.PAUSE_FILE).unlink()
    env.beat(T0 + 31)
    assert env.tick(T0 + 31)['mode'] == 'active'


@pytest.mark.parametrize('status', ['ACTIVE', 'LOCKED'])
def test_another_live_prediction_blocks_until_it_ends(env, status):
    env.start()
    env.remote.rows.append({'id': 'soren', 'title': '次の 48試合で建国できる？',
                            'status': status, 'outcomes': []})
    assert env.tick()['mode'] == 'blocked'
    assert env.remote.posts() == []
    env.remote.rows[0]['status'] = 'RESOLVED'
    env.beat(T0 + 31)
    assert env.tick(T0 + 31)['mode'] == 'active'
    assert len(env.remote.posts()) == 1


def test_no_wager_after_chapter_one(env):
    env.start()
    env.split(T0 + 10)
    assert env.tick(T0 + 10)['mode'] == 'late'
    assert env.remote.posts() == []


def test_no_wager_after_the_creation_cutoff(env):
    env.start()
    env.beat(T0 + 901)
    assert env.tick(T0 + 901)['mode'] == 'late'
    assert env.remote.posts() == []


@pytest.mark.parametrize('case', [
    'not_ready', 'operation', 'candidate', 'retiring', 'other_game', 'other_runtime',
    'stale_heartbeat', 'local_env', 'bad_attempt_id',
])
def test_no_wager_without_a_live_production_attempt(env, case):
    env.start()
    if case == 'not_ready':
        env.canonical(phase='switching')
    elif case in ('operation', 'candidate'):
        env.canonical(**{case: {'x': 1}})
    elif case == 'retiring':
        env.canonical(retiring=[{'x': 1}])
    elif case == 'other_game':
        env.canonical(game='nethack')
    elif case == 'other_runtime':
        env.canonical(RID2)
    elif case == 'stale_heartbeat':
        env.beat(T0)
    elif case == 'local_env':
        env.write_timer({**env.timer, 'env': 'local'})
    else:
        env.write_timer({**env.timer, 'attempt_id': 'a0009-' + RID})
    at = T0 + 121 if case == 'stale_heartbeat' else T0
    assert env.tick(at) == {'mode': 'idle', 'error': None}
    assert env.remote.calls == [] and env.factory_calls == 0


def test_missed_start_never_creates(env):
    env.replaced_by_pending(T0, reason='no_start_seen')
    assert env.tick()['mode'] == 'idle'
    assert env.remote.calls == []


def test_poll_interval_and_error_backoff(env):
    env.start()
    env.tick()
    calls = len(env.remote.calls)
    env.beat(T0 + 29)
    env.tick(T0 + 29)
    assert len(env.remote.calls) == calls
    env.remote.failure = api.APIError('transport')
    env.beat(T0 + 30)
    assert env.tick(T0 + 30)['error'] == 'transport'
    calls = len(env.remote.calls)
    env.beat(T0 + 329)
    env.tick(T0 + 329)
    assert len(env.remote.calls) == calls
    env.remote.failure = None
    env.beat(T0 + 330)
    assert env.tick(T0 + 330)['mode'] == 'active'


def test_one_wager_per_attempt(env):
    env.start()
    env.tick()
    env.remote.rows[0]['status'] = 'CANCELED'  # canceled by an operator
    env.beat(T0 + 31)
    assert env.tick(T0 + 31)['mode'] == 'canceled'
    env.beat(T0 + 62)
    assert env.tick(T0 + 62)['mode'] == 'canceled'
    assert len(env.remote.posts()) == 1


# B. POST safety -------------------------------------------------------------


def test_attempted_is_durable_before_the_post(env):
    env.start()
    seen = []
    env.remote.on_create = lambda: seen.append(env.row()['attempted'])
    env.tick()
    assert seen == [True]


def test_timed_out_post_is_adopted_when_found(env):
    env.start()
    env.remote.after_create = api.APIError('transport')
    assert env.tick()['error'] == 'transport'
    env.beat(T0 + 301)
    assert env.tick(T0 + 301)['mode'] == 'active'
    assert env.row()['id'] == 'prediction-0'
    assert len(env.remote.posts()) == 1


def test_unknown_create_is_never_posted_again(env):
    env.start()
    env.remote.create_error = api.APIError('transport')
    env.tick()
    env.remote.create_error = None
    for at in (T0 + 301, T0 + 602):
        env.beat(at)
        assert env.tick(at)['error'] == 'create_unknown'
    # A new attempt must not open a second wager over the ambiguous one.
    env.start(T0 + 903, number=2)
    assert env.tick(T0 + 903)['error'] == 'create_unknown'
    assert len(env.remote.posts()) == 1


def test_rejected_post_may_be_retried(env):
    env.start()
    env.remote.create_error = api.APIError('rejected', rejected=True)
    assert env.tick()['error'] == 'rejected'
    assert env.row()['attempted'] is False
    env.remote.create_error = None
    env.beat(T0 + 301)
    assert env.tick(T0 + 301)['mode'] == 'active'
    assert len(env.remote.posts()) == 2


def test_rejected_post_is_dropped_once_the_attempt_ended(env):
    env.start()
    env.remote.create_error = api.APIError('rejected', rejected=True)
    env.tick()
    env.remote.create_error = None
    env.dnf(T0 + 10)
    assert env.tick(T0 + 10)['mode'] == 'canceled'
    assert len(env.remote.posts()) == 1


def test_attempt_changing_during_the_get_cancels_the_unsent_intent(env):
    env.start()
    env.remote.on_list = lambda: env.start(number=2)
    assert env.tick()['mode'] == 'canceled'
    assert env.remote.posts() == []
    assert env.row()['status'] == 'CANCELED' and env.row()['attempted'] is False


# C. settlement --------------------------------------------------------------


def _result(status='finished', **over):
    base = {'status': status, 'pb_updated': False, 'pb_eligible': status == 'finished',
            'total_verdict': None, 'dnf_reason': None, 'source': 'timer'}
    base.update(over)
    return base


def _win(index):
    return {'action': 'resolve', 'index': index}


def _back(cause):
    return {'action': 'cancel', 'reason': cause}


@pytest.mark.parametrize('result, first, pb', [
    (_result(pb_updated=True, total_verdict='gold'), _win(0), _win(0)),
    (_result(total_verdict='red'), _win(0), _win(1)),
    (_result(total_verdict='gold'), _win(0), _win(0)),
    (_result(pb_eligible=False), _back('ineligible_finish'), _back('ineligible_finish')),
    (_result('dnf', dnf_reason='game_over'), _win(1), _win(2)),
    (_result('dnf', dnf_reason='stalled'), _win(1), _win(2)),
    (_result('dnf', dnf_reason='stopped'), _back('stopped'), _back('stopped')),
    (_result('dnf', dnf_reason='mystery'), _back('unknown'), _back('unknown')),
    (_result('dnf'), _back('unknown'), _back('unknown')),
    (_result('unknown'), _back('unknown'), _back('unknown')),
    (_result(pb_eligible=None), _back('unknown'), _back('unknown')),
])
def test_decision_table(result, first, pb):
    assert p.decide({'kind': 'first'}, result) == first
    assert p.decide({'kind': 'pb'}, result) == pb


def test_ineligible_finish_can_be_graded_by_switching_the_constant(monkeypatch):
    monkeypatch.setattr(p, 'INELIGIBLE_FINISH_REFUNDS', False)
    result = _result(pb_eligible=False)
    assert p.decide({'kind': 'pb'}, result) == _win(1)
    assert p.decide({'kind': 'first'}, result) == _win(0)


def test_truncated_history_row_is_unknown():
    row = {'status': 'finished', 'truncated': True, 'attempt_id': 'a0001-' + RID}
    assert p._result_from(row, 'attempts')['status'] == 'unknown'


@pytest.mark.parametrize('pb_total, index', [(10_000_000, 0), (1, 1)])
def test_finish_resolves_against_the_starting_pb(env, pb_total, index):
    env.start(pb_total=pb_total)
    env.tick()
    env.finished(T0 + 100)
    assert env.tick(T0 + 100)['mode'] == 'resolved'
    assert env.remote.rows[0]['winning_outcome_id'] == f'outcome-{index}'


def test_refinish_that_already_owns_the_pb_still_counts_as_a_new_pb(env):
    env.start(pb_total=10_000_000)
    env.tick()
    env.split(T0 + 99, 9)
    # records.json was saved, then the process died before the timer was.
    _first, saved = timer_mod.finish(env.timer, env.records, ms(T0 + 100))
    again, _ = timer_mod.finish(env.timer, saved, ms(T0 + 100))
    assert again['pb_updated'] is False and again['total_verdict'] == 'gold'
    assert again['pb_attempt_id'] == again['attempt_id']
    env.write_timer(again)
    env.tick(T0 + 100)
    assert env.remote.rows[0]['winning_outcome_id'] == 'outcome-0'


def test_active_prediction_is_locked_before_it_is_resolved(env):
    env.start()
    env.tick()
    env.dnf(T0 + 5)  # a new settlement bypasses the poll cooldown
    assert env.tick(T0 + 5)['mode'] == 'resolved'
    assert env.remote.patches() == [('PATCH', 'LOCKED', None),
                                    ('PATCH', 'RESOLVED', 'outcome-1')]


def test_one_sided_bets_are_refunded_and_recorded(env):
    env.remote.bets = [1, 0]
    env.start()
    env.tick()
    env.dnf(T0 + 5)
    assert env.tick(T0 + 5)['mode'] == 'canceled'
    assert env.remote.rows[0]['status'] == 'CANCELED'
    [recorded] = env.board()
    assert recorded['corner'] == 'hanjuku-speedrun'
    assert recorded['cancel_reason'] == 'no-contest'
    assert list(env.root.glob(p.CANCEL_SNAPSHOT_PREFIX + '*')) == []


def test_resolution_is_recorded_under_the_speedrun_corner(env):
    env.remote.bets = [1, 1]
    env.start()
    env.tick()
    env.dnf(T0 + 5)
    env.tick(T0 + 5)
    assert [r['corner'] for r in env.board()] == ['hanjuku-speedrun']


def test_failed_leaderboard_write_is_retried_once(env, monkeypatch):
    env.remote.bets = [1, 1]
    env.start()
    env.tick()
    env.dnf(T0 + 5)
    real = leaderboard.record_resolved

    def broken(*_args, **_kwargs):
        raise OSError('disk')

    monkeypatch.setattr(leaderboard, 'record_resolved', broken)
    assert env.tick(T0 + 5)['error'] == 'leaderboard'
    assert env.row()['status'] not in p.DONE
    monkeypatch.setattr(leaderboard, 'record_resolved', real)
    patches = len(env.remote.patches())
    assert env.tick(T0 + 306)['mode'] == 'resolved'
    assert len(env.remote.patches()) == patches
    assert len(env.board()) == 1


def test_interruption_refund_is_not_recorded(env):
    env.remote.bets = [1, 1]
    env.start()
    env.tick()
    env.dnf(T0 + 5, 'stopped')
    assert env.tick(T0 + 5)['cancel_cause'] == 'stopped'
    assert env.remote.patches() == [('PATCH', 'CANCELED', None)]
    assert env.board() == []


def test_lost_refund_response_is_not_recorded_as_no_contest(env):
    env.start()
    env.tick()
    env.dnf(T0 + 5, 'stopped')
    env.remote.patch_failure = api.APIError('transport')
    env.tick(T0 + 5)
    env.remote.patch_failure = None
    env.remote.rows[0].update(status='CANCELED')
    for outcome in env.remote.rows[0]['outcomes']:
        outcome.update(users=0, channel_points=0)
    assert env.tick(T0 + 306)['mode'] == 'canceled'
    assert env.board() == []


def test_decision_is_durable_and_unchanged_across_a_failed_patch(env):
    env.start()
    env.tick()
    env.dnf(T0 + 5)
    env.remote.patch_failure = api.APIError('transport')
    assert env.tick(T0 + 5)['error'] == 'transport'
    assert env.row()['decision'] == _win(1)
    # Later RTA files cannot change what was already decided.
    env.start(T0 + 300, number=2)
    env.remote.patch_failure = None
    assert env.tick(T0 + 306)['mode'] == 'resolved'
    assert env.remote.rows[0]['winning_outcome_id'] == 'outcome-1'


# D. retreat, replacement and result location --------------------------------


def _ended_row(env, **kwargs):
    saved = (env.timer, env.records)
    env.dnf(T0 + 20, **kwargs)
    row = store.attempt_row(env.timer)
    env.timer, env.records = saved
    return row


def test_result_is_read_from_history_after_the_runtime_changed(env):
    env.start()
    env.tick()
    env.history(_ended_row(env))
    env.replaced_by_pending(T0 + 30)
    assert env.tick(T0 + 31)['mode'] == 'resolved'
    assert env.row()['result']['source'] == 'attempts'
    assert env.remote.rows[0]['winning_outcome_id'] == 'outcome-1'


@pytest.mark.parametrize('reason, cause', [
    (None, 'runtime_replaced'), ('no_start_seen', 'no_start_seen')])
def test_missing_result_is_refunded_only_after_the_grace(env, reason, cause):
    env.start()
    env.tick()
    env.replaced_by_pending(T0 + 60, reason=reason)
    env.tick(T0 + 60)
    env.tick(T0 + 659)
    assert env.remote.patches() == []
    assert env.tick(T0 + 661)['cancel_cause'] == cause
    assert env.remote.rows[0]['status'] == 'CANCELED'


def test_history_row_arriving_within_the_grace_settles_normally(env):
    env.start()
    env.tick()
    ended = _ended_row(env)
    env.replaced_by_pending(T0 + 60)
    env.tick(T0 + 60)
    env.history(ended)
    assert env.tick(T0 + 120)['mode'] == 'resolved'


def test_running_timer_on_a_retired_seat_is_refunded_after_the_grace(env):
    env.start()
    env.tick()
    env.canonical(RID2, game='nethack')
    env.tick(T0 + 60)
    assert env.tick(T0 + 661)['cancel_cause'] == 'runtime_replaced'


def test_recovered_runtime_refunds_the_old_attempt_then_wagers_the_new_one(env):
    env.start()
    env.tick()
    old = _ended_row(env, terminal='recovered')
    env.history(old)
    env.start(T0 + 40, number=2)
    assert env.tick(T0 + 40)['cancel_cause'] == 'stopped'
    env.beat(T0 + 71)
    assert env.tick(T0 + 71)['mode'] == 'active'
    assert env.row()['attempt_no'] == 2
    assert len(env.remote.posts()) == 2


def test_betting_locks_early_when_chapter_one_is_cleared(env):
    env.start()
    env.tick()
    env.split(T0 + 40)
    assert env.tick(T0 + 40)['status'] == 'LOCKED'
    assert env.remote.patches() == [('PATCH', 'LOCKED', None)]


def _snapshot(directory):
    return {path.name: (path.read_bytes(), path.stat().st_mtime_ns)
            for path in sorted(directory.iterdir())}


def test_reading_bad_rta_files_has_no_side_effects(env):
    env.start()
    env.tick()
    (env.data / store.RECORDS_FILE).write_text('{broken', encoding='utf-8')
    (env.data / store.ATTEMPTS_FILE).write_text('not json\n[]\n', encoding='utf-8')
    env.write_timer({**env.timer, 'schema': 99})
    before = _snapshot(env.data)
    env.tick(T0 + 31)
    assert _snapshot(env.data) == before
    # A valid but replaced timer makes the damaged history get read too.
    env.replaced_by_pending(T0 + 62)
    before = _snapshot(env.data)
    env.tick(T0 + 62)
    assert _snapshot(env.data) == before


def test_data_dir_override_is_honoured(env, monkeypatch, tmp_path):
    env.data = tmp_path / 'elsewhere'
    monkeypatch.setenv(store.DATA_DIR_ENV, str(env.data))
    env.start()
    assert env.tick()['mode'] == 'active'


def test_history_is_not_read_while_the_attempt_is_running(env, monkeypatch):
    env.start()
    env.history()
    reads = []
    real = Path.read_bytes

    def counting(path):
        if path.name == store.ATTEMPTS_FILE:
            reads.append(path)
        return real(path)

    monkeypatch.setattr(Path, 'read_bytes', counting)
    env.tick()
    env.beat(T0 + 31)
    env.tick(T0 + 31)
    assert reads == []
    env.replaced_by_pending(T0 + 62)
    env.tick(T0 + 62)
    assert reads  # the counter does see the read once it happens


# E. separation --------------------------------------------------------------


def test_uses_only_its_own_state_files(env):
    env.start()
    env.tick()
    env.dnf(T0 + 5)
    env.tick(T0 + 5)
    assert (env.root / p.FILE).exists() and (env.root / p.HEALTH_FILE).exists()
    assert (env.root / p.LOCK).exists()
    for other in ('hanjuku_predictions.json', 'hanjuku_speedrun_predictions.json',
                  'hanjuku_predictions_health.json', 'locks/hanjuku-predictions.lock',
                  'locks/hanjuku-speedrun-predictions.lock'):
        assert not (env.root / other).exists()


def test_concurrent_tick_does_nothing(env):
    env.start()
    with p.locked(env.root) as acquired:
        assert acquired
        assert env.tick() == {'mode': 'pending', 'error': None}
    assert not (env.root / p.FILE).exists()
    assert env.remote.calls == []


@pytest.mark.parametrize('title', [
    '次の 48試合で建国できる？', '半熟英雄：どこまでゲーム到達できるか？ #0123456789ab'])
def test_other_owners_predictions_are_never_adopted(env, title):
    env.start()
    env.remote.create_error = api.APIError('transport')
    env.tick()
    env.remote.rows.append({'id': 'foreign', 'title': title, 'status': 'ACTIVE',
                            'outcomes': []})
    env.beat(T0 + 301)
    assert env.tick(T0 + 301)['error'] == 'create_unknown'
    assert env.row()['id'] is None
    assert env.remote.patches() == []


def test_tick_never_raises(env):
    env.start()

    def explode(_g):
        raise RuntimeError('boom')

    assert p.tick(env.g, now=T0, client_factory=explode)['mode'] == 'error'


def test_unreadable_canonical_state_is_an_error_not_a_crash(env):
    (env.root / 'game_switch.json').write_text('{broken', encoding='utf-8')
    assert env.tick()['mode'] == 'error'
    assert env.factory_calls == 0


def test_invalid_ledger_is_never_rewritten(env):
    env.start()
    env.tick()
    state = env.state()
    state['round']['title'] = 'someone else'
    atomic_write_json(env.root / p.FILE, state)
    before = (env.root / p.FILE).read_bytes()
    assert env.tick(T0 + 31) == {'mode': 'error', 'error': 'invalid_state'}
    assert (env.root / p.FILE).read_bytes() == before
    health = json.loads((env.root / p.HEALTH_FILE).read_text(encoding='utf-8'))
    assert health['last_error'] == 'invalid_state'


def test_idle_tick_reads_no_settings_and_writes_nothing(env):
    assert env.tick() == {'mode': 'idle', 'error': None}
    assert env.factory_calls == 0
    assert list(env.root.iterdir()) == []


def test_summary_carries_no_titles_or_ids(env):
    env.start()
    outcome = env.tick()
    text = json.dumps(outcome, ensure_ascii=False)
    assert env.row()['nonce'] not in text and 'prediction-0' not in text


# F. hook placement ----------------------------------------------------------


def test_corner_loop_hook_sits_outside_the_input_gate():
    source = (ROOT / 'src/docich/retro_corner.py').read_text(encoding='utf-8')
    loop = source[source.index('    def _wait_hanjuku'):
                  source.index('    def _retry_restoring_tick')]
    original = "module('hanjuku_predictions').tick(\n                self.g, owned_identity)"
    call = 'rta_predictions.tick(self.g)'
    assert original in loop
    assert loop.index('shared_section(self.g.state_dir, adapter.observe)') < loop.index(call)
    assert loop.index(call) < loop.index('with self._locked():', loop.index(original))


def test_rotation_hook_runs_even_when_rotation_is_disabled():
    source = (ROOT / 'src/docich/corner_rotation.py').read_text(encoding='utf-8')
    soren = source.index('soren_prediction_tick(self.g)')
    call = source.index('rta_predictions.tick(self.g)')
    assert soren < call < source.index('if not rotation_enabled(self.g):', soren)
    # The hanjuku and soren ticks stay the only matches of the older contract.
    assert source.count('prediction_tick(self.g)') == 2
