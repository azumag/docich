"""Viewer poll before a stalemate cutoff (owner 2026-12-24)."""
import json
from unittest import mock

import pytest

from docich.hanjuku_speedrun import hanjuku_run
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_speedrun.rta import stalemate, stalemate_poll
from docich.mystery_api import APIError, PollHelix

IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g999-abcdef01',
            'generation': 999, 'lease_id': 'lease-1'}
LIMIT = stalemate.LIMIT_S


def run_state(*, stages=1, chapter=2, seconds=LIMIT, **extra):
    return {
        'playing': True, 'gameplay_seen': True, 'phase': 'field',
        'battle_active': False, 'clear_ending_seen': False,
        'stalemate': {'stages': stages, 'chapter': chapter,
                      'seconds': seconds, 'limit': LIMIT},
        **extra,
    }


def frame(seed=2):
    return Frame(256, 224, bytes([seed]) * (256 * 224 * 3))


def write_run(runtime, standoff, **extra):
    (runtime / 'hanjuku_run.json').write_text(json.dumps({
        **IDENTITY, 'frame_sha256': frame(1).digest(), 'phase': 'field',
        'name_entered': True, 'gameplay_seen': True, 'playing': True,
        'observations': 5, 'observed_monotonic': 1000., 'observed_at': 1000.,
        'last_input_monotonic': 999., 'last_input_observations': 5,
        'stalemate': standoff, **extra,
    }))


def observe(runtime, *, now=1001., wall=1001.):
    with mock.patch.object(hanjuku_run, 'classify', return_value='field'):
        return hanjuku_run.observe(runtime, IDENTITY, frame(2), now=now, wall=wall)


class FakePoll:
    def __init__(self, *, votes=(0, 0), create_error=None, list_error=None,
                 end_error=None):
        self.votes = list(votes)
        self.create_error = create_error
        self.list_error = list_error
        self.end_error = end_error
        self.created = []
        self.ended = []
        self.rows = []

    def _row(self, status='ACTIVE'):
        return {
            'id': 'poll-1', 'status': status, 'title': stalemate_poll.QUESTION,
            'choices': [
                {'id': str(index), 'title': title, 'votes': self.votes[index]}
                for index, title in enumerate(stalemate_poll.CHOICES)
            ],
        }

    def create(self, title, choices, duration_s):
        self.created.append((title, tuple(choices), duration_s))
        if self.create_error:
            raise self.create_error
        self.rows = [self._row('ACTIVE')]
        return list(self.rows)

    def list(self, poll_id=None):
        if self.list_error:
            raise self.list_error
        return list(self.rows)

    def end(self, poll_id):
        self.ended.append(poll_id)
        if self.end_error:
            raise self.end_error
        self.rows = [self._row('TERMINATED')]
        return list(self.rows)


def tick(runtime, run, client, *, chat=None, now=1000.):
    return stalemate_poll.tick(
        None, runtime, IDENTITY, run, chat=chat, now=now,
        client_factory=lambda g: (client, None))


def test_poll_asks_once_and_waits_for_votes(tmp_path):
    client = FakePoll()
    chats = []
    result = tick(tmp_path, run_state(), client,
                  chat=lambda g, text, key: chats.append((text, key)))
    assert result == {'action': 'poll_created', 'poll_id': 'poll-1'}
    assert client.created == [(stalemate_poll.QUESTION,
                               stalemate_poll.CHOICES, stalemate_poll.DURATION_S)]
    assert [text for text, _ in chats] == [stalemate_poll.QUESTION + '（投票は10分間）']
    state = json.loads((tmp_path / stalemate_poll.FILE).read_text())
    assert (state['mode'], state['status'], state['poll_id']) == (
        'poll', 'active', 'poll-1')
    # A repeated tick while the poll is live does not announce or create again.
    assert tick(tmp_path, run_state(), client, chat=lambda g, text, key: chats.append(text),
                now=1010) == {'action': 'waiting', 'poll_id': 'poll-1'}
    assert len(client.created) == 1 and len(chats) == 1
    # The bot observation waits instead of ending the attempt.
    write_run(tmp_path, run_state()['stalemate'])
    state = observe(tmp_path)
    assert state['terminal_reason'] is None
    assert state['stalemate']['seconds'] > LIMIT


def test_progress_cancels_the_active_poll(tmp_path):
    client = FakePoll()
    tick(tmp_path, run_state(), client)
    result = tick(tmp_path, run_state(stages=2, seconds=0), client, now=1010)
    assert result == {'action': 'cancelled'}
    assert client.ended == ['poll-1']
    state = json.loads((tmp_path / stalemate_poll.FILE).read_text())
    assert (state['status'], state['poll_id']) == ('cancelled', None)
    write_run(tmp_path, run_state(stages=2, seconds=0)['stalemate'])
    assert observe(tmp_path)['terminal_reason'] is None


def test_maintain_resets_the_clock_and_asks_again_later(tmp_path):
    client = FakePoll()
    tick(tmp_path, run_state(), client)
    client.votes = [1, 3]
    client.rows = [client._row('COMPLETED')]
    assert tick(tmp_path, run_state(), client, now=1010) == {
        'action': 'maintain', 'votes': [1, 3]}
    state = json.loads((tmp_path / stalemate_poll.FILE).read_text())
    token = state['hold_token']
    assert token and state['status'] == 'maintain' and state['awaiting_hold'] is True
    # The bot observation resets the no-progress clock once for this token.
    write_run(tmp_path, run_state()['stalemate'])
    observed = observe(tmp_path)
    assert observed['terminal_reason'] is None
    assert observed['stalemate']['seconds'] == 0.0
    assert observed['stalemate_hold_token'] == token
    # The next tick observes the reset and clears awaiting_hold.
    assert tick(tmp_path, run_state(seconds=0), client, now=1011) == {
        'action': 'hold_applied'}
    # Another full limit without progress asks a new poll.
    client.votes = [0, 0]
    assert tick(tmp_path, run_state(), client, now=2000)['action'] == 'poll_created'
    assert len(client.created) == 2
    assert json.loads((tmp_path / stalemate_poll.FILE).read_text())['ask_token'] != state['ask_token']


def test_cutoff_votes_end_the_attempt_with_durable_evidence(tmp_path):
    client = FakePoll()
    tick(tmp_path, run_state(), client)
    client.votes = [5, 1]
    client.rows = [client._row('COMPLETED')]
    assert tick(tmp_path, run_state(), client, now=1010) == {
        'action': 'cutoff', 'votes': [5, 1]}
    write_run(tmp_path, run_state()['stalemate'])
    state = observe(tmp_path)
    assert state['terminal_reason'] == stalemate.REASON
    assert state['terminal_evidence'] == stalemate.EVIDENCE
    assert hanjuku_run.terminal(tmp_path, IDENTITY)['terminal_reason'] == stalemate.REASON


@pytest.mark.parametrize('votes', [(0, 0), (2, 2)])
def test_tie_or_no_votes_keeps_running(tmp_path, votes):
    client = FakePoll()
    tick(tmp_path, run_state(), client)
    client.votes = list(votes)
    client.rows = [client._row('COMPLETED')]
    assert tick(tmp_path, run_state(), client, now=1010)['action'] == 'maintain'


def test_disabled_polls_keep_the_automatic_cutoff(tmp_path):
    client = FakePoll()
    result = stalemate_poll.tick(
        None, tmp_path, IDENTITY, run_state(), now=1000,
        client_factory=lambda g: (None, 'disabled'))
    assert result == {'action': 'auto', 'reason': 'disabled'}
    assert client.created == []
    write_run(tmp_path, run_state()['stalemate'])
    assert observe(tmp_path)['terminal_reason'] == stalemate.REASON


def test_poll_feature_switch_keeps_the_automatic_cutoff(tmp_path, monkeypatch):
    monkeypatch.setenv(stalemate_poll.ENV, '0')
    client = FakePoll()
    assert stalemate_poll.tick(
        None, tmp_path, IDENTITY, run_state(), now=1000,
        client_factory=lambda g: (client, None)) == {'action': 'disabled'}
    write_run(tmp_path, run_state()['stalemate'])
    assert observe(tmp_path)['terminal_reason'] == stalemate.REASON


def test_create_failure_retries_then_keeps_the_run_going(tmp_path):
    client = FakePoll(create_error=APIError('rejected'))
    chats = []
    assert tick(tmp_path, run_state(), client,
                chat=lambda g, text, key: chats.append(text),
                now=1000) == {'action': 'create_failed', 'error': 'rejected'}
    assert len(chats) == 1 and len(client.created) == 1
    assert tick(tmp_path, run_state(), client, now=1010) == {'action': 'create_retry_wait'}
    assert len(client.created) == 1
    assert tick(tmp_path, run_state(), client, now=1016)['action'] == 'create_failed'
    assert len(client.created) == 2 and len(chats) == 1
    assert tick(tmp_path, run_state(), client, now=1300) == {
        'action': 'maintain', 'reason': 'poll_create_failed'}
    state = json.loads((tmp_path / stalemate_poll.FILE).read_text())
    assert state['status'] == 'maintain' and state['cutoff_token'] is None
    write_run(tmp_path, run_state()['stalemate'])
    assert observe(tmp_path)['terminal_reason'] is None


def test_unreadable_settings_keep_the_run_going(tmp_path):
    def broken(_g):
        raise APIError('configuration')
    assert stalemate_poll.tick(None, tmp_path, IDENTITY, run_state(), now=1000,
                               client_factory=broken) == {'action': 'waiting', 'error': 'configuration'}
    write_run(tmp_path, run_state()['stalemate'])
    assert observe(tmp_path)['terminal_reason'] is None


def test_unreadable_active_poll_keeps_the_run_going_after_grace(tmp_path):
    client = FakePoll()
    tick(tmp_path, run_state(), client, now=1000)
    client.list_error = APIError('transport')
    assert tick(tmp_path, run_state(), client, now=1010) == {
        'action': 'waiting', 'error': 'transport'}
    # deadline = 1000 + 600 + 15 = 1615; read give-up adds 120 seconds.
    assert tick(tmp_path, run_state(), client, now=1736) == {
        'action': 'maintain', 'reason': 'poll_unreadable'}


class _FakeResponse:
    def __init__(self, body):
        self.body = body

    def read(self, limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeOpener:
    def __init__(self, body):
        self.body = body
        self.requests = []

    def open(self, request, timeout=5):
        self.requests.append(request)
        return _FakeResponse(self.body)


def test_poll_helix_end_terminates_the_poll():
    opener = _FakeOpener(json.dumps({'data': [{
        'id': 'poll-1', 'status': 'TERMINATED', 'title': 'q',
        'choices': [{'id': '1', 'title': 'a'}, {'id': '2', 'title': 'b'}],
    }]}).encode())
    client = PollHelix('token', 'client', 'broadcaster', opener=opener)
    rows = client.end('poll-1')
    assert rows[0]['status'] == 'TERMINATED'
    request = opener.requests[0]
    assert request.get_method() == 'PATCH'
    payload = json.loads(request.data.decode())
    assert payload == {'broadcaster_id': 'broadcaster', 'id': 'poll-1',
                       'status': 'TERMINATED'}
