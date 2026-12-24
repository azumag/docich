"""Ask viewers whether to end a stalemate attempt (owner 2026-12-24).

The existing stalemate cutoff ends a run after hours without a new stage.
When the shared Twitch poll client is available, the corner instead asks the
viewers:

* ``打ち切る`` (cut off) wins only with strictly more votes than
  ``現状維持`` (keep going); ties, zero votes and unreadable results keep the
  run going, and so does a poll that cannot be created, read or ended.
* Any new stage while the poll is active cancels the poll and the cutoff.
* ``現状維持`` restarts the no-progress clock for the same limit again.

The corner side owns the network poll and the durable state file; the bot
observation only reads that file, so no network call ever blocks game input.
Only when polls are disabled or unconfigured does the automatic cutoff remain.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import time
import uuid

from docich.game_switch import atomic_write_json
from . import stalemate

FILE = 'hanjuku_rta_stalemate_poll.json'
SCHEMA = 1
IDENTITY = stalemate.IDENTITY
ENV = 'DOCICH_HANJUKU_RTA_STALEMATE_POLL'
QUESTION = '前進がありませんので打ち切ろうと思いますが、いかがでしょうか？'
CHOICES = ('打ち切る', '現状維持')
# 120 s closed before the owner could answer (g1841 2026-12-24, 0:0): the stream
# itself lags, and the game goes on meanwhile, so a long poll costs nothing.
DURATION_S = 600
END_GRACE_S = 15
CREATE_RETRY_S = 15
CREATE_GIVEUP_S = 300
READ_RETRY_S = 15
READ_GIVEUP_S = 120
FILE_LIMIT = 16 * 1024
STATUSES = frozenset({'idle', 'active', 'maintain', 'cutoff', 'cancelled'})


def _identity(value):
    if not isinstance(value, dict):
        return None
    out = {key: value.get(key) for key in IDENTITY}
    if (out['game'] != 'hanjuku-speedrun'
            or not isinstance(out['runtime_id'], str) or not out['runtime_id']
            or type(out['generation']) is not int
            or not isinstance(out['lease_id'], str) or not out['lease_id']):
        return None
    return out


def _now(value):
    if type(value) in (int, float) and math.isfinite(value):
        return float(value)
    return time.time()


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _token(value):
    return value if isinstance(value, str) and value and len(value) <= 128 else None


def _read(runtime, identity):
    path = Path(runtime) / FILE
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > FILE_LIMIT:
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(data, dict) or data.get('schema') != SCHEMA:
        return {}
    if any(data.get(key) != value for key, value in identity.items()):
        return {}
    if data.get('mode') not in {'poll', 'auto'} or data.get('status') not in STATUSES:
        return {}
    return data


def _write(runtime, state):
    atomic_write_json(Path(runtime) / FILE, state)


def _base(identity, mode, now):
    return {
        'schema': SCHEMA,
        **identity,
        'mode': mode,
        'status': 'idle',
        'poll_id': None,
        'ask_token': None,
        'asked_stages': None,
        'asked_chapter': None,
        'asked_seconds': None,
        'announced_token': None,
        'created_at': None,
        'deadline_at': None,
        'last_create_attempt': None,
        'create_failed_since': None,
        'last_read_attempt': None,
        'last_error': None,
        'hold_token': None,
        'awaiting_hold': False,
        'cutoff_token': None,
        'cutoff_stages': None,
        'cutoff_chapter': None,
        'cutoff_votes': None,
        'maintain_votes': None,
        'decided_at': None,
        'updated_at': now,
    }


def _standoff(run):
    value = run.get('stalemate') if isinstance(run, dict) else None
    if not isinstance(value, dict):
        return None
    stages = value.get('stages')
    seconds = value.get('seconds')
    limit = value.get('limit')
    if (type(stages) is not int or not _finite(seconds) or type(limit) is not int):
        return None
    chapter = value.get('chapter')
    if chapter is not None and type(chapter) is not int:
        return None
    return {'stages': stages, 'chapter': chapter,
            'seconds': float(seconds), 'limit': limit}


def _eligible(run):
    return (isinstance(run, dict)
            and run.get('playing') is True
            and run.get('gameplay_seen') is True
            and run.get('clear_ending_seen') is not True
            and run.get('battle_active') is not True
            and run.get('phase') != 'battle'
            and not run.get('terminal_candidate')
            and not run.get('terminal_reason'))


def bot_signal(runtime, identity, standoff, *, hold_token=None):
    """Read-only decision for the bot observation.

    Returns ``mode`` (``poll`` or ``auto``), whether a cutoff is approved now
    (``cutoff``) and a new ``hold_token`` when a ``現状維持`` decision reset
    the clock.  A missing or foreign state file keeps the historical automatic
    cutoff, so local runs and old attempts are unaffected.
    """
    ident = _identity(identity)
    if ident is None:
        return {'mode': 'auto', 'cutoff': True, 'hold_token': None}
    state = _read(runtime, ident)
    if not state or state.get('mode') != 'poll':
        return {'mode': 'auto', 'cutoff': True, 'hold_token': None}
    token = _token(state.get('hold_token'))
    if token and token != hold_token:
        return {'mode': 'poll', 'cutoff': False, 'hold_token': token}
    approved = False
    if isinstance(standoff, dict) and state.get('status') == 'cutoff':
        approved = (_token(state.get('cutoff_token')) is not None
                    and state.get('cutoff_stages') == standoff.get('stages')
                    and state.get('cutoff_chapter') == standoff.get('chapter'))
    return {'mode': 'poll', 'cutoff': approved, 'hold_token': token}


def _event(runtime, payload):
    try:
        from docich.hanjuku_speedrun.hanjuku_run import event
        event(Path(runtime), {'at': time.time(), **payload})
    except Exception:
        pass


def _default_chat(g, text, key):
    from docich.trading.soren_output import enqueue_chat
    enqueue_chat(g, text, source='retro-corner', delivery_key=key)


def _send_chat(chat, g, text, key):
    try:
        (chat or _default_chat)(g, text, key)
        return True
    except Exception:
        return False


def _poll_row(client, poll_id):
    rows = client.list(poll_id)
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and row.get('id') == poll_id:
            return row
    return None


def _votes(row):
    from docich.mystery_api import poll_choice_votes
    votes = poll_choice_votes(row)
    return votes if isinstance(votes, list) and len(votes) == len(CHOICES) else None


def _maintain(state, votes, now, reason=None):
    state.update(
        status='maintain', poll_id=None, hold_token=uuid.uuid4().hex,
        awaiting_hold=True, maintain_votes=votes, cutoff_votes=None,
        cutoff_token=None, cutoff_stages=None, cutoff_chapter=None,
        ask_token=None, asked_stages=None, asked_chapter=None,
        announced_token=None, create_failed_since=None, decided_at=now,
        updated_at=now, last_error=reason,
    )


def _unanswered(state, now, reason, runtime):
    """No countable vote: the run goes on (owner 2026-12-24) and is asked later."""
    _maintain(state, None, now, reason)
    _write(runtime, state)
    _event(runtime, {'event': 'stalemate_poll_unanswered', 'reason': reason})
    return {'action': 'maintain', 'reason': reason}


def _decide(state, standoff, votes, now, runtime):
    if votes[0] > votes[1]:
        state.update(
            status='cutoff', poll_id=None, cutoff_token=uuid.uuid4().hex,
            cutoff_stages=standoff['stages'], cutoff_chapter=standoff['chapter'],
            cutoff_votes=list(votes), maintain_votes=None, decided_at=now,
            updated_at=now, last_error=None,
        )
        _write(runtime, state)
        _event(runtime, {'event': 'stalemate_poll_cutoff', 'votes': list(votes)})
        return {'action': 'cutoff', 'votes': list(votes)}
    _maintain(state, list(votes), now)
    _write(runtime, state)
    _event(runtime, {'event': 'stalemate_poll_maintain', 'votes': list(votes)})
    return {'action': 'maintain', 'votes': list(votes)}


def _active_tick(client, state, standoff, now, runtime):
    poll_id = _token(state.get('poll_id'))
    if not poll_id:
        state.update(status='idle', updated_at=now)
        _write(runtime, state)
        return {'action': 'idle'}
    deadline = state.get('deadline_at')
    if not _finite(deadline):
        created = state.get('created_at')
        deadline = (_finite(created) and float(created) or now) + DURATION_S + END_GRACE_S
        state['deadline_at'] = deadline
    try:
        row = _poll_row(client, poll_id)
    except Exception as exc:
        code = getattr(exc, 'code', 'transport')
        state.update(last_read_attempt=now, last_error=code, updated_at=now)
        if now >= float(deadline) + READ_GIVEUP_S:
            return _unanswered(state, now, 'poll_unreadable', runtime)
        _write(runtime, state)
        return {'action': 'waiting', 'error': code}
    if row is None:
        state.update(last_read_attempt=now, last_error='not_found', updated_at=now)
        if now >= float(deadline) + READ_GIVEUP_S:
            return _unanswered(state, now, 'poll_not_found', runtime)
        _write(runtime, state)
        return {'action': 'waiting', 'error': 'not_found'}
    status = row.get('status')
    if status == 'ACTIVE':
        if now >= float(deadline):
            try:
                ended = client.end(poll_id)
                row = None
                for item in ended if isinstance(ended, list) else ():
                    if isinstance(item, dict) and item.get('id') == poll_id:
                        row = item
                        break
                if row is None:
                    row = _poll_row(client, poll_id)
            except Exception as exc:
                code = getattr(exc, 'code', 'transport')
                state.update(last_error=code, updated_at=now)
                if now >= float(deadline) + 60:
                    return _unanswered(state, now, 'poll_end_failed', runtime)
                _write(runtime, state)
                return {'action': 'waiting', 'error': code}
            if row is None:
                if now >= float(deadline) + 60:
                    return _unanswered(state, now, 'poll_end_unreadable', runtime)
                return {'action': 'waiting', 'error': 'poll_end_unreadable'}
            status = row.get('status')
        else:
            return {'action': 'waiting', 'poll_id': poll_id}
    if status == 'ACTIVE':
        if now >= float(deadline) + 60:
            return _unanswered(state, now, 'poll_still_active', runtime)
        return {'action': 'waiting', 'poll_id': poll_id}
    votes = _votes(row)
    if votes is None:
        state.update(last_read_attempt=now, last_error='votes_unreadable', updated_at=now)
        if now >= float(deadline) + READ_GIVEUP_S:
            return _unanswered(state, now, 'poll_votes_unreadable', runtime)
        _write(runtime, state)
        return {'action': 'waiting', 'error': 'votes_unreadable'}
    return _decide(state, standoff, votes, now, runtime)


def tick(g, runtime, identity, run, *, chat=None, now=None, client_factory=None):
    """Corner-side poll tick.  Never raises; returns a bounded summary."""
    try:
        runtime = Path(runtime)
        ident = _identity(identity)
        if ident is None:
            return {'action': 'idle'}
        now = _now(now)
        if os.environ.get(ENV, '1') == '0' or not stalemate.enabled():
            return {'action': 'disabled'}
        standoff = _standoff(run)
        failed = False
        if client_factory is None:
            from docich.mystery_api import configured_poll_client as client_factory
        try:
            client, reason = client_factory(g)
        except Exception as exc:
            # Unreadable settings are not a switched-off poll: ask once they read.
            client, reason, failed = None, getattr(exc, 'code', 'configuration'), True
        state = _read(runtime, ident)
        created = not state
        if created:
            state = _base(ident, 'poll' if client is not None or failed else 'auto', now)
        if client is None and failed:
            state.update(mode='poll', updated_at=now, last_error=reason)
            _write(runtime, state)
            return {'action': 'waiting', 'error': reason}
        if client is None:
            if (state.get('mode') != 'auto' or state.get('status') != 'idle'
                    or state.get('poll_id') is not None):
                state.update(mode='auto', status='idle', poll_id=None,
                             updated_at=now, last_error=reason)
                _write(runtime, state)
            return {'action': 'auto', 'reason': reason}
        changed = created
        if state.get('mode') != 'poll':
            state['mode'] = 'poll'
            state['updated_at'] = now
            changed = True
        if standoff is None:
            if changed:
                _write(runtime, state)
            return {'action': 'idle'}
        status = state.get('status')
        if run.get('terminal_reason') and status == 'active':
            poll_id = _token(state.get('poll_id'))
            if poll_id:
                try:
                    client.end(poll_id)
                except Exception:
                    pass
            state.update(status='cancelled', poll_id=None, updated_at=now,
                         last_error=None)
            _write(runtime, state)
            return {'action': 'cancelled'}
        if status == 'active':
            asked = state.get('asked_stages')
            if asked is not None and standoff['stages'] != asked:
                poll_id = _token(state.get('poll_id'))
                if poll_id:
                    try:
                        client.end(poll_id)
                    except Exception:
                        pass
                state.update(status='cancelled', poll_id=None, updated_at=now,
                             last_error=None)
                _write(runtime, state)
                _send_chat(chat, g, '前進がありましたので打ち切りはキャンセルします。',
                           f"{ident['runtime_id']}:{standoff['stages']}:cancel")
                _event(runtime, {'event': 'stalemate_poll_cancelled',
                                 'stages': standoff['stages']})
                return {'action': 'cancelled'}
            if changed:
                _write(runtime, state)
            return _active_tick(client, state, standoff, now, runtime)
        if status == 'cutoff':
            if (state.get('cutoff_stages') != standoff['stages']
                    or state.get('cutoff_chapter') != standoff['chapter']):
                state.update(status='idle', cutoff_token=None, cutoff_stages=None,
                             cutoff_chapter=None, cutoff_votes=None,
                             updated_at=now)
                _write(runtime, state)
                return {'action': 'cutoff_cancelled'}
            if changed:
                _write(runtime, state)
            return {'action': 'cutoff_pending'}
        if status == 'maintain' and state.get('awaiting_hold'):
            if not stalemate.due(standoff):
                state.update(awaiting_hold=False, updated_at=now)
                _write(runtime, state)
                return {'action': 'hold_applied'}
            if changed:
                _write(runtime, state)
            return {'action': 'awaiting_hold'}
        if not stalemate.due(standoff):
            if changed:
                _write(runtime, state)
            return {'action': 'idle'}
        if not _eligible(run):
            if changed:
                _write(runtime, state)
            return {'action': 'waiting_phase'}
        ask_token = _token(state.get('ask_token'))
        if (not ask_token
                or state.get('asked_stages') != standoff['stages']
                or state.get('asked_chapter') != standoff['chapter']):
            ask_token = uuid.uuid4().hex
            state.update(
                status='idle', poll_id=None, ask_token=ask_token,
                asked_stages=standoff['stages'],
                asked_chapter=standoff['chapter'],
                asked_seconds=standoff['seconds'],
                announced_token=None, create_failed_since=None,
                last_create_attempt=None, last_read_attempt=None,
                last_error=None, updated_at=now,
            )
            changed = True
        if state.get('announced_token') != ask_token:
            _send_chat(chat, g, f'{QUESTION}（投票は{DURATION_S // 60}分間）',
                       f"{ident['runtime_id']}:{standoff['stages']}:{ask_token}:ask")
            state['announced_token'] = ask_token
            state['updated_at'] = now
            changed = True
        failed_since = state.get('create_failed_since')
        if _finite(failed_since):
            if now - float(failed_since) >= CREATE_GIVEUP_S:
                return _unanswered(state, now, 'poll_create_failed', runtime)
            last_attempt = state.get('last_create_attempt')
            if _finite(last_attempt) and now - float(last_attempt) < CREATE_RETRY_S:
                if changed:
                    _write(runtime, state)
                return {'action': 'create_retry_wait'}
        try:
            rows = client.create(QUESTION, list(CHOICES), DURATION_S)
            row = rows[0] if isinstance(rows, list) and rows else None
            if not isinstance(row, dict) or not _token(row.get('id')):
                raise RuntimeError('invalid_response')
        except Exception as exc:
            code = getattr(exc, 'code', 'transport')
            if not _finite(failed_since):
                state['create_failed_since'] = now
                failed_since = now
            state.update(last_create_attempt=now, last_error=code, updated_at=now)
            if now - float(failed_since) >= CREATE_GIVEUP_S:
                return _unanswered(state, now, 'poll_create_failed', runtime)
            _write(runtime, state)
            return {'action': 'create_failed', 'error': code}
        state.update(
            status='active', poll_id=row['id'], created_at=now,
            deadline_at=now + DURATION_S + END_GRACE_S,
            last_create_attempt=now, create_failed_since=None,
            last_read_attempt=None, last_error=None, updated_at=now,
        )
        _write(runtime, state)
        _event(runtime, {'event': 'stalemate_poll_created', 'poll_id': row['id'],
                         'stages': standoff['stages']})
        return {'action': 'poll_created', 'poll_id': row['id']}
    except Exception as exc:
        return {'action': 'error', 'error': type(exc).__name__}
