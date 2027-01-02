#!/usr/bin/env python3
"""PAPER program: confirmed boundary, nine ordered narrations, restore."""
import argparse
import datetime as dt
import fcntl
import json
import inspect
import os
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Mapping
import time
from zoneinfo import ZoneInfo

from .adapters import make_coordinator_adapter
from .adapters.program import PAPER_VIEW_NAME, make_program_view_adapter
from .config import load_global
from .corner_boundary import CornerWaitExpired, program_slot
from .game_switch import (GameSwitchError, GameSwitchStore,
                          TERMINAL_RECEIPT_STATUSES, atomic_write_json,
                          new_request_id, validate_request_id)
from .overlay_queue import OVERLAY_BODY_LIMIT
from .tmux import Tmux
from .trading.presentation import write_presentation
from .trading.soren_output import (
    clean_generation_model_metadata, enqueue_paper_corner_speech, send_overlay,
)

# Each fixed slot gets a bounded generation attempt before its own fallback.
NARRATION_AI_RETRIES = 2
NARRATION_SCHEMA = 3
# A prefetched generation is bounded by its own retry budget (retries × the
# per-call overall timeout of script_timeout_s + transport grace) plus this
# slack. Only a provider that ignores its own timeout can hit it.
PREFETCH_WAIT_GRACE_S = 60
# Advisory Soren radio gate. The radio treats a missing/expired flag as
# inactive, so the flag carries a sliding expiry refreshed on every segment.
# If narration makes no progress for this long the radio resumes fail-open.
PAPER_FLAG_TTL_S = 1800
# Soren's durable PAPER delivery names carry this source marker.  The marker
# is intentionally checked on the basename rather than by inspecting speech
# text, which must never become a source-of-truth for lifecycle decisions.
PAPER_AUDIO_SUFFIXES = ("_crypto_paper.txt", "_crypto_paper.playing")
SPEECH_SOURCE_PHASES = frozenset({"waiting", "playing", "retry_wait"})
# After each slot, poll the Soren PAPER audio queue and current playback
# source before advancing. The same bounded monitor gates the final restore.
SPEECH_DRAIN_TIMEOUT_S = 1800
SPEECH_DRAIN_POLL_S = 2.0
# Require the queues/playing state to stay empty for several consecutive polls
# so the brief hand-off gap between the comment queue and the say queue cannot
# make the corner end mid-sentence.
SPEECH_DRAIN_STABLE_POLLS = 3
TRADING_WINDOW_LOCK_FILE = 'locks/paper-trading-window.lock'


@contextmanager
def trading_window_lock(g):
    """Serialize every create/kill decision for the managed trading window.

    The paper-corner timer runs every minute while deploy-time worker reloads
    are independent owner-only operations.  Without a shared lock the minute
    tick can observe the empty window gap inside a reload and create a second
    worker before the reload creates its verified replacement.  The lock is
    held only around window inspection/replacement; the potentially long corner
    tick itself is outside it.
    """
    path = Path(g.state_dir) / TRADING_WINDOW_LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    handle = path.open('a+', encoding='utf-8')
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _ensure_trading_window_unlocked(g, tmux=None) -> str:
    """Recreate the shared trading window when missing or dead.

    Safety net for Issue #219 (shared docich session/worker loss during
    switches). Creates only; a live pane is never touched. Best-effort: any
    failure returns a reason instead of raising, so the corner tick outcome
    is unaffected. Gated on paper_worker_enabled, mirroring cmd_up.
    Returns 'ok' | 'disabled' | 'created' | 'recreated' | 'unavailable:<why>'.
    """
    try:
        trading = getattr(g, 'trading', None)
        if not getattr(trading, 'paper_worker_enabled', False):
            return 'disabled'
        tm = tmux if tmux is not None else Tmux()
        tm.ensure_session()
        # ``trading`` is a reserved managed window name, but tmux names are not
        # unique.  A name-targeted probe fails once duplicates exist, and the
        # legacy unchecked kill then silently removed nothing before creating
        # yet another window.  Enumerate stable IDs so this best-effort safety
        # net never multiplies duplicates; live duplicates are left for the
        # deployment reload operator, which can wait for their process trees.
        refs = [ref for ref in tm.window_refs_checked() if ref.name == 'trading']
        if refs:
            states = [
                pane
                for ref in refs
                for pane in tm.pane_states_for_window_checked(ref.window_id)
            ]
            if len(refs) == 1 and states and not any(pane.dead for pane in states):
                return 'ok'
            if any(not pane.dead for pane in states):
                raise RuntimeError('live trading window state is unsafe to replace')
            old_window_ids = {ref.window_id for ref in refs}
            for ref in refs:
                tm.kill_window_id(ref.window_id)
            remaining_ids = {ref.window_id for ref in tm.window_refs_checked()}
            if old_window_ids & remaining_ids:
                raise RuntimeError('trading window stop incomplete')
            action = 'recreated'
        else:
            action = 'created'
        bin_path = str(Path(__file__).resolve().parents[2] / 'bin' / 'docich')
        tm.new_window_checked('trading', [bin_path, '--config', str(g.config_path), 'run', 'trading'])
        return action
    except Exception as exc:
        return f'unavailable:{type(exc).__name__}'


def ensure_trading_window(g, tmux=None) -> str:
    """Best-effort trading-window safety net serialized with operator reloads."""
    trading = getattr(g, 'trading', None)
    if not getattr(trading, 'paper_worker_enabled', False):
        return 'disabled'
    try:
        with trading_window_lock(g):
            return _ensure_trading_window_unlocked(g, tmux=tmux)
    except Exception as exc:
        return f'unavailable:{type(exc).__name__}'


class PaperCornerError(RuntimeError):
    """User-facing failure in the daily PAPER corner."""


def _safe_detail(value: BaseException | str) -> str:
    return str(value).replace("\n", " ")[:240]


class PaperCornerManager:
    def __init__(self, g, *, clock=time.time, sleep=time.sleep, overlay=send_overlay, speech=enqueue_paper_corner_speech,
                 coordinator=None, stream_game=None, stream_paper=None):
        self.g, self.clock, self.sleep = g, clock, sleep
        self.overlay, self.speech = overlay, speech
        import tomllib
        config_doc = tomllib.loads(g.config_path.read_text())
        raw = config_doc.get('paper_corner', {})
        self.enabled = raw.get('enabled', False)
        self.hour = raw.get('start_hour', 22)
        self.tz = ZoneInfo(raw.get('timezone', 'Asia/Tokyo'))
        if type(self.enabled) is not bool or type(self.hour) is not int or not 0 <= self.hour <= 23:
            raise ValueError('invalid paper corner schedule')
        # Optional AI narration/improvement delegation. Empty means fallback-only
        # narration or no improvement job (end of corner).
        self.script_agents = self._optional_agents(config_doc, raw, 'script_agents')
        self.direct_script_agents = self._optional_agents(config_doc, raw, 'direct_script_agents')
        from .trading.cli import _paper_corner_improve_agents
        self.improve_agents = _paper_corner_improve_agents(g)
        script_timeout = raw.get('script_timeout_s', 180)
        if type(script_timeout) is not int or not 1 <= script_timeout <= 1800:
            raise ValueError('invalid paper corner script timeout')
        self.script_timeout = script_timeout
        self._stream_game = stream_game or self._default_stream_game
        self._stream_paper = stream_paper or self._default_stream_paper
        self.path = g.state_dir / 'paper_corner.json'
        self.trading_dir = g.state_dir / 'trading'
        self.presentation = g.state_dir / 'trading/presentation.json'
        self.tick_guard_path = g.state_dir / 'locks' / 'paper-corner-tick.lock'
        # Delivery/dedupe namespace for announcements. The scheduled corner
        # delivers each announcement once per day; out-of-band runners (manual
        # tests) override this so they neither replay nor consume the daily
        # corner's audio deliveries.
        self.delivery_scope = 'paper-corner'
        self.store = GameSwitchStore(g.state_dir)
        # A prefetch worker abandoned at its wait deadline; no new narration
        # worker starts until it has actually exited.
        self._stale_prefetch = None
        if coordinator is None:
            from .game_switch import GameSwitchCoordinator
            from .stream_category import commit_hook

            def _factory(spec):
                if spec.game == PAPER_VIEW_NAME:
                    return make_program_view_adapter(g, spec)
                return make_coordinator_adapter(g, spec)

            coordinator = GameSwitchCoordinator(
                self.store, _factory, post_commit=commit_hook(g)
            )
        self.coordinator = coordinator

    def _default_stream_game(self, game: str) -> None:
        from .stream_category import announce_stream_game

        announce_stream_game(self.g, game)

    def _default_stream_paper(self) -> None:
        from .stream_category import announce_stream_paper

        announce_stream_paper(self.g)

    def _announce_stream_game(self, game: str | None) -> None:
        """Best-effort category/title restoration for a real game."""
        if not isinstance(game, str) or not game:
            return
        try:
            self._stream_game(game)
        except Exception as exc:
            print(
                f"[stream-game] status=failed game={game} detail={_safe_detail(exc)}",
                file=sys.stderr,
            )

    def _announce_stream_paper(self) -> None:
        """Best-effort category/title update for the synthetic PAPER view."""
        try:
            self._stream_paper()
        except Exception as exc:
            print(
                f"[stream-game] status=failed game={PAPER_VIEW_NAME} detail={_safe_detail(exc)}",
                file=sys.stderr,
            )

    def _announce_stream_restore(self, previous: object) -> None:
        if previous == PAPER_VIEW_NAME:
            self._announce_stream_paper()
        else:
            self._announce_stream_game(previous)

    @staticmethod
    def _optional_agents(doc, raw, key: str) -> str:
        value = raw.get(key, '')
        if value is None:
            return ''
        if not isinstance(value, str):
            raise ValueError(f'invalid paper corner {key}')
        from .llm.policy import resolve_toml_chain
        try:
            return resolve_toml_chain(doc, value)
        except ValueError:
            return ''

    def save(self, state):
        if state.get('status') == 'active':
            from .corner_ownership import bind_runtime
            bind_runtime(self.store, state, PAPER_VIEW_NAME)
            if state.get('display_mode') not in ('paper', 'live'):
                state['display_mode'] = 'paper'
        elif 'display_mode' in state:
            # The dashboard must never keep the LIVE theme after the corner
            # ended, failed, or restored the game view.
            state['display_mode'] = 'paper'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, state)

    def _advance_interval_cursor(self, state, corner_key, boundary):
        """Advance a narration cursor only for a successfully completed corner."""
        if boundary is None or state.get('ai_failure_reason'):
            return False
        try:
            from .trading.corner_interval import _upsert_cursor_exclusive, _ensure_cursor_table
            import sqlite3 as _sqlite3

            db_path = self.trading_dir / "paper.sqlite3"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            filled_at, fill_id = float(boundary[0]), str(boundary[1])
            key_fn = None
            if corner_key == 'live':
                from .trading.dashboard_live_snapshot import _live_fill_order
                key_fn = _live_fill_order
            _ensure_cursor_table(db_path)
            conn = _sqlite3.connect(f"file:{str(db_path.resolve())}?mode=rw", uri=True)
            try:
                conn.row_factory = _sqlite3.Row
                _upsert_cursor_exclusive(conn, corner_key, filled_at, fill_id, self.clock(), key_fn=key_fn)
                conn.commit()
            finally:
                conn.close()
            return True
        except Exception:
            return False

    def reconcile_terminal_failure(self):
        """Persist proven recovery before a later corner changes the display.

        A read-only terminal observation is temporary: once the next game is
        active, the old failed record no longer matches its previous game.
        Use the normal writer guard and hold canonical ownership stable while
        settling that record. Preserve the original error and completion time.
        """
        from .corner_terminal import normalize_terminal_paper_failure
        from .game_switch import GameSwitchBusyError

        def reconcile():
            state = self._read_state()
            if state.get('status') != 'failed':
                return 'unchanged'
            try:
                with self.store.lock(exclusive=False):
                    terminal = normalize_terminal_paper_failure(self.g.state_dir, state)
                    if terminal is state:
                        return 'unchanged'
                    self.save(terminal)
                    return 'reconciled'
            except GameSwitchBusyError:
                return 'switch-busy'

        return self._with_guard(reconcile)

    def settle_released_failure(self, request_id):
        """Retire a pre-start PAPER owner after rotation proves its slot free."""
        try:
            request_id = validate_request_id(request_id)
        except (TypeError, ValueError, GameSwitchError):
            return False

        def settle():
            try:
                with self.store.lock(exclusive=True):
                    state = self._read_state()
                    if (state.get('status') != 'starting'
                            or state.get('rotation_request_id') != request_id
                            or state.get('started_at') is not None):
                        return False
                    canonical, missing = self.store.canonical.load()
                    if (missing or canonical.get('phase') not in ('idle', 'ready')
                            or any(canonical.get(key) is not None for key in
                                   ('operation', 'request_id', 'deadline_at',
                                    'candidate', 'previous'))
                            or canonical.get('retiring')):
                        return False
                    active = canonical.get('active')
                    if (not isinstance(active, dict)
                            or active.get('game') in (None, PAPER_VIEW_NAME)
                            or any(not isinstance(active.get(key), str) or not active[key]
                                   for key in ('game', 'runtime_id', 'lease_id'))
                            or type(active.get('generation')) is not int
                            or active['generation'] < 1):
                        return False
                    receipt = self.store.receipts.load(request_id)
                    if (isinstance(receipt, dict)
                            and receipt.get('status') not in TERMINAL_RECEIPT_STATUSES):
                        return False
                    if any(row.get('request_id') == request_id
                           for row in self.store.receipts.queued()):
                        return False
                    state.update(status='interrupted',
                                 completed_at=state.get('completed_at') or self.clock(),
                                 end_reason='released-failure-before-start')
                    self.save(state)
                    # stop_manual() writes a durable marker for a *starting*
                    # owner. Leaving this old request's marker behind would
                    # make the next owner restore right after it starts (the
                    # old stop carries over). Clear it under the same guards
                    # that proved the old owner released; Doushi's settle does
                    # the same.
                    from .corner_rotation import clear_rotation_stop_request
                    clear_rotation_stop_request(self.g, self.path)
                    return True
            except (OSError, ValueError, GameSwitchError):
                return False

        return self._with_guard(settle) is True

    def summary(self):
        try:
            data = json.loads((self.g.state_dir / 'trading/status.json').read_text())
            from decimal import Decimal
            capital = Decimal(data['capital_reference'])
            deployed = Decimal(data['deployed_reference'])
            if not capital.is_finite() or not deployed.is_finite():
                raise ValueError('nonfinite money')
            positions = len(data['open_positions'])
            # Data age (not the worker heartbeat): a freshly started but
            # failing cycle must not look fresh. Older files without snapshot
            # fields fall back to the cycle timestamp.
            import math
            data_as_of = data.get('snapshot_generated_at')
            if data_as_of is None:
                worker_summary = data.get('worker_summary')
                if isinstance(worker_summary, dict):
                    data_as_of = worker_summary.get('last_success_at', data.get('last_cycle_at'))
                else:
                    data_as_of = data.get('last_cycle_at')
            # Non-finite snapshot ages fail safe to stale, never fresh.
            age_base = float(data_as_of)
            stale = (not math.isfinite(age_base)
                     or self.clock() - age_base > max(180, self.g.trading.interval_s * 3))
            text = f'模擬資金{capital:,.0f}円、投入額{deployed:,.0f}円、保有は{positions}銘柄です。'
            if stale:
                text += '集計が古いため、最新状況は確認待ちです。'
            return text
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
            return '現在の集計は確認待ちです。'

    def _event_id(self, state, key) -> str:
        """Delivery/dedupe key for one announcement (never expires)."""
        scope = state.get('delivery_scope') or self.delivery_scope
        return f'{scope}:{state.get("date", "nodate")}:{key}'

    def announce(self, state, key, text) -> None:
        """Deliver a one-off corner announcement (overlay+speech, durable)."""
        reports = state.setdefault('reports', {})
        key = str(key)
        if key not in reports:
            reports[key] = {'text': str(text), 'overlay': False, 'speech': False}
            self.save(state)
        report = reports[key]
        event_id = self._event_id(state, key)
        if not report['overlay']:
            # The fullscreen dashboard owns the whole frame while the corner is
            # on air, so only the pre-switch notice uses the shared event
            # overlay. Marking the durable report as handled keeps restarts
            # idempotent without making a hidden overlay delivery later.
            if key == 'switch-notice':
                # The overlay queue rejects bodies over OVERLAY_BODY_LIMIT,
                # while narration segments are legitimately longer for speech.
                # Truncate only the overlay copy; state and speech keep the
                # full text.
                overlay_body = report['text'][:OVERLAY_BODY_LIMIT]
                self.overlay(self.g, {'ts': int(self.clock()), 'category': 'system', 'level': 'info',
                                     'title': '暗号通貨コーナー', 'body': overlay_body, 'source_id': event_id})
            report['overlay'] = True
            self.save(state)
        if not report['speech']:
            speech_kwargs = {}
            generation_model = clean_generation_model_metadata(report.get('generation_model'))
            if generation_model:
                try:
                    parameters = inspect.signature(self.speech).parameters.values()
                    accepts_model = any(
                        parameter.kind is inspect.Parameter.VAR_KEYWORD
                        or (parameter.name == 'generation_model'
                            and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                                   inspect.Parameter.KEYWORD_ONLY))
                        for parameter in parameters
                    )
                except (TypeError, ValueError):
                    accepts_model = False
                if accepts_model:
                    speech_kwargs['generation_model'] = generation_model
            self.speech(self.g, report['text'], event_id=event_id, **speech_kwargs)
            report['speech'] = True
            self.save(state)

    def opening_text(self) -> str:
        return ('PAPER・暗号資産コーナーです。ゲーム画面を取引ダッシュボードに'
                '切り替えました。相場・BOTの判断・保有の順で、話すネタが尽きるまでお送りします。'
                + self.summary())

    def deliver(self, state, slot, text):
        """Durably deliver one periodic/end message without repeating the intro."""
        self.announce(state, str(slot), str(text))

    def _paper_flag_path(self):
        from .trading.soren_output import resolve_soren_root

        return resolve_soren_root(self.g) / "tmp" / ".paper_corner_active"

    def _refresh_paper_flag(self, state) -> None:
        """Advertise the program-view window to the Soren radio (advisory only).

        The radio suppresses new generation only while the flag's ``ends_at`` is
        in the future, so the expiry is refreshed on every segment. Failures are
        swallowed: the radio treats a missing/broken flag as inactive, and a
        stalled corner lets the radio resume fail-open instead of staying muted.
        """
        if state.get('status') != 'active':
            return
        try:
            flag = self._paper_flag_path()
            flag.parent.mkdir(parents=True, exist_ok=True)
            now = self.clock()
            atomic_write_json(flag, {
                'date': state.get('date'),
                'started_at': state.get('started_at'),
                'progress_at': state.get('last_progress_at', state.get('started_at')),
                'ends_at': now + PAPER_FLAG_TTL_S,
            })
        except Exception:
            pass

    def _clear_paper_flag(self) -> None:
        try:
            self._paper_flag_path().unlink(missing_ok=True)
        except Exception:
            pass

    @staticmethod
    def _is_paper_audio_path(value: str) -> bool:
        name = Path(str(value or "")).name
        return any(name.endswith(suffix) for suffix in PAPER_AUDIO_SUFFIXES)

    def _current_speech_source(self, root: Path) -> str:
        """Classify Soren's current playback metadata without reading content.

        ``current_source`` is written as ``owner|phase|content|timestamp|label``
        by Soren's ``say_enqueue.sh``.  A well-formed, mutually consistent
        PAPER path/label proves PAPER playback; a well-formed non-PAPER pair
        proves an unrelated source.  Missing or contradictory metadata remains
        unknown so a concurrent ``speaking.json`` state keeps the old
        fail-safe behavior.
        """
        source_file = root / "tmp/.say_queue/current_source"
        try:
            raw = source_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "unknown"
        fields = raw.rstrip("\n").split("|", 4)
        if len(fields) != 5:
            return "unknown"
        owner, phase, content, timestamp, label = fields
        if not owner or phase not in SPEECH_SOURCE_PHASES or not content:
            return "unknown"
        if not timestamp.isdigit():
            return "unknown"
        path_is_paper = self._is_paper_audio_path(content)
        label_is_paper = label == "crypto_paper" or label.startswith("crypto_paper:")
        if path_is_paper != label_is_paper:
            return "unknown"
        return "paper" if path_is_paper else "other"

    def _pending_speech(self) -> bool:
        """True while this corner's audio is still queued or being spoken.

        PAPER's comment queue filenames and Soren's current-source metadata are
        source-specific.  Derived ``.say_queue`` files are not independently
        attributable to PAPER, so they do not block a restore unless the
        current source proves PAPER.  An unreadable/malformed source together
        with ``speaking.json`` remains pending to preserve the old fail-safe;
        unrelated, well-formed playback is allowed to drain independently.
        """
        try:
            from .trading.soren_output import resolve_soren_root

            root = resolve_soren_root(self.g)
            comment_queue = root / "tmp/.comment_queue"
            comment_items = list(comment_queue.glob("comment_*.txt"))
            comment_items.extend(comment_queue.glob("comment_*.playing"))
            if any(self._is_paper_audio_path(str(item)) for item in comment_items):
                return True
            source = self._current_speech_source(root)
            if source == "paper":
                return True
            speaking = (root / "tmp/state/speaking.json").exists()
            if speaking and source != "other":
                return True
            if source == "unknown":
                return True
        except Exception:
            # A source read/parse failure must not weaken the previous
            # speech-drain safety boundary.
            return True
        return False

    def _wait_for_speech(self, state) -> bool:
        """Wait for the enqueued narration to finish playing (bounded).

        Keeps the corner (and the program slot) while speech drains so the
        display is not handed back mid-sentence. Progress is re-advertised so
        the watchdog and radio gate see a live corner; an audio worker that
        never drains is bounded by ``SPEECH_DRAIN_TIMEOUT_S``.
        """
        deadline = self.clock() + SPEECH_DRAIN_TIMEOUT_S
        stable = 0
        while True:
            if self._pending_speech():
                stable = 0
            else:
                stable += 1
                if stable >= SPEECH_DRAIN_STABLE_POLLS:
                    if state.pop('speech_drain_timeout', None):
                        self.save(state)
                    return True
            if self.clock() >= deadline:
                state['speech_drain_timeout'] = True
                self.save(state)
                return False
            # Keep the liveness marker and radio gate fresh while waiting.
            state['last_progress_at'] = self.clock()
            self._refresh_paper_flag(state)
            self.save(state)
            self.sleep(SPEECH_DRAIN_POLL_S)
        return True

    def _end_text(self, state) -> str:
        # Date-stamped so the player-side duplicate suppression (which hashes
        # file content) does not mistake tonight's closing for a replay of a
        # previous corner's identical line and skip it unheard.
        try:
            day = dt.date.fromisoformat(str(state.get('date')))
            return f'{day.month}月{day.day}日のPAPER・暗号資産コーナーを終え、通常の短報に戻ります。'
        except (ValueError, TypeError):
            return 'PAPER・暗号資産コーナーを終え、通常の短報に戻ります。'

    def _ensure_fallback_script(self, state) -> None:
        """Install the finite deterministic narration set once.

        Every slot has its own offline text if AI is unavailable or fails.
        """
        from .trading.corner_script import (
            MAX_SEGMENT_CHARS,
            SEGMENT_KEYS,
            build_facts,
            render_fallback,
        )

        existing = state.get('fallback_segments')
        if (isinstance(existing, dict)
                and all(str(i) in existing for i in range(1, len(SEGMENT_KEYS) + 1))):
            return

        try:
            segments = render_fallback(build_facts(self.trading_dir, now=self.clock()))
        except Exception as exc:
            state['fallback_error'] = _safe_detail(exc)
            segments = render_fallback({})
        prepared = {}
        for index, key in enumerate(SEGMENT_KEYS, start=1):
            text = str(segments.get(key, '')).strip()
            if not text:
                text = str(render_fallback({}).get(key, '')).strip()
            prepared[str(index)] = text[:MAX_SEGMENT_CHARS]
        state['fallback_segments'] = prepared
        self.save(state)

    def _record_live_session_and_refresh_fallback(self, state) -> None:
        if state.get('status') != 'active' or state.get('started_at') is None:
            return
        try:
            from .trading.corner_script import MAX_SEGMENT_CHARS, SEGMENT_KEYS, build_facts, render_fallback
            from .trading.dashboard_live_snapshot import build_live_dashboard_snapshot
            from .trading.session_comparison import update_live_session_history

            snapshot = build_live_dashboard_snapshot(self.trading_dir, now=self.clock())
            if snapshot.get('available'):
                update_live_session_history(
                    self.trading_dir, state, snapshot.get('performance') or {},
                    now=self.clock(),
                )
            segments = render_fallback(build_facts(self.trading_dir, now=self.clock()))
            text = str(segments.get('live', '')).strip()
            if not text:
                text = str(render_fallback({}).get('live', '')).strip()
            if text:
                prepared = dict(state.get('fallback_segments') or {})
                prepared[str(SEGMENT_KEYS.index('live') + 1)] = text[:MAX_SEGMENT_CHARS]
                state['fallback_segments'] = prepared
            state['live_fallback_started_at'] = float(state.get('started_at'))
            self.save(state)
        except Exception:
            pass

    def _script_agents_for_dispatch(self, env: Mapping[str, str] | None = None) -> str:
        effective = os.environ if env is None else env
        flag = effective.get('DOCICH_PAPER_SCRIPT_DIRECT_ENABLED', '0')
        if flag == '1':
            from .llm.policy import direct_chain

            agents = self.direct_script_agents
            if not agents:
                return ''
            try:
                direct_chain(agents, effective, max_agents=8)
            except (TypeError, ValueError):
                return ''
            return agents
        if flag == '0':
            return self.script_agents
        # Invalid opt-in never silently starts either paid or CLI-backed work.
        return ''

    def _ai_narration_enabled(self) -> bool:
        return bool(self._script_agents_for_dispatch())

    @staticmethod
    def _covered_topics(state) -> list:
        raw = state.get('covered_topics')
        return [str(item) for item in raw] if isinstance(raw, list) else []

    def _next_narration_item(self, state, index) -> dict:
        """Generate exactly one fixed slot, or reuse its durable text."""
        from .trading.corner_script import SEGMENT_KEYS

        key = f'script:{index}'
        reports = state.get('reports') if isinstance(state.get('reports'), dict) else {}
        report = reports.get(key)
        if isinstance(report, dict) and isinstance(report.get('text'), str) and report['text']:
            if report.get('slot') != SEGMENT_KEYS[index - 1]:
                raise PaperCornerError(f'narration state slot mismatch: {key}')
            return {'key': key, 'text': report['text'], 'topic': ''}
        if report is not None:
            raise PaperCornerError(f'narration state incomplete: {key}')

        fallback_text = self._fallback_text(state, index)
        item = self._generate_narration_text(index, self._covered_topics(state), fallback_text)
        return self._record_narration_item(state, index, item)

    @staticmethod
    def _fallback_text(state, index) -> str:
        """The durable offline text for one slot (empty when unavailable)."""
        from .trading.corner_script import SEGMENT_KEYS, render_fallback

        slot = SEGMENT_KEYS[index - 1]
        segments = state.get('fallback_segments', {})
        text = str(segments.get(str(index), '')).strip() if isinstance(segments, dict) else ''
        if not text:
            text = str(render_fallback({}).get(slot, '')).strip()
        return text

    @staticmethod
    def _fallback_item(index, fallback_text, *, failure=None) -> dict:
        from .trading.corner_script import SEGMENT_KEYS, SEGMENT_LABELS

        slot = SEGMENT_KEYS[index - 1]
        text = str(fallback_text or '').strip()
        if not text:
            raise PaperCornerError(f'fallback unavailable for {slot}')
        return {'text': text, 'topic': SEGMENT_LABELS[slot], 'source': 'fallback',
                'failure': failure}

    def _generate_narration_text(self, index, covered, fallback_text, *, cancel=None) -> dict:
        """Generate one slot's text without touching shared state.

        Runs unchanged from a prefetch worker thread, so it must not read or
        write ``state``/``save`` (the caller owns those on the main thread).
        The real-AI gate travels in a private ``env`` copy: mutating
        ``os.environ`` here would race with other narration workers. Returns
        the fallback item with a bounded ``failure`` reason when AI is
        unavailable, exhausted, or the caller cancelled the prefetch.
        """
        from .trading.corner_script import SEGMENT_KEYS, generate_next_narration

        slot = SEGMENT_KEYS[index - 1]
        dispatch_env = dict(os.environ)
        agents = self._script_agents_for_dispatch(dispatch_env)
        if not agents:
            return self._fallback_item(index, fallback_text)

        last_reason = 'generation-failed'
        dispatch_env['DOCICH_ALLOW_REAL_AI'] = '1'
        for _ in range(NARRATION_AI_RETRIES):
            if cancel is not None and cancel.is_set():
                last_reason = 'prefetch-cancelled'
                break
            try:
                result = generate_next_narration(
                    self.g,
                    trading_dir=self.trading_dir,
                    agents=agents,
                    timeout=self.script_timeout,
                    covered=covered,
                    target_key=slot,
                    now=self.clock(),
                    env=dispatch_env,
                )
            except Exception as exc:
                last_reason = _safe_detail(exc)
                continue
            status = result.get('status') if isinstance(result, dict) else None
            if status == 'item' and isinstance(result.get('text'), str) and result['text'].strip():
                item = {'text': result['text'].strip(),
                        'topic': str(result.get('topic', '')), 'source': 'ai',
                        'failure': None}
                generation_model = result.get('generation_model')
                generation_model = clean_generation_model_metadata(generation_model)
                if generation_model:
                    item['generation_model'] = generation_model
                return item
            last_reason = ('model-done' if status == 'done' else
                           str(result.get('reason') or 'generation-failed')[:120]
                           if isinstance(result, dict) else 'invalid-response')
        return self._fallback_item(index, fallback_text, failure=last_reason)

    def _record_narration_item(self, state, index, item) -> dict:
        """Persist a generated item's failure summary and return the loop item."""
        from .trading.corner_script import SEGMENT_KEYS

        slot = SEGMENT_KEYS[index - 1]
        failure = item.get('failure')
        if failure:
            state.setdefault('generation_failures', {})[slot] = failure
            # Keep the existing summary fields for diagnostics; unlike the old
            # loop, one failed slot does not disable AI for later slots.
            state['ai_failed'] = True
            state['ai_failure_reason'] = failure
            state['degraded'] = True
            self.save(state)
        result = {'key': f'script:{index}', 'text': item['text'],
                  'topic': item.get('topic', ''), 'source': item.get('source', 'fallback')}
        if item.get('generation_model'):
            result['generation_model'] = item['generation_model']
        return result

    def _start_prefetch(self, state, index, report):
        """Generate one future slot in the background while speech drains.

        The worker computes text only; every state write stays on the main
        thread and happens when the result is consumed. Returns a handle for
        :meth:`_consume_prefetch`, or ``None`` when there is nothing to do.
        """
        from .trading.corner_script import SEGMENT_KEYS, covered_entry

        if index < 1 or index > len(SEGMENT_KEYS) or not self._ai_narration_enabled():
            return None
        stale = self._stale_prefetch
        if stale is not None:
            if stale['thread'].is_alive():
                # Never run two narration workers at once: an abandoned
                # timeout worker may still hold a provider call.
                return None
            self._stale_prefetch = None
        reports = state.get('reports') if isinstance(state.get('reports'), dict) else {}
        if reports.get(f'script:{index}') is not None:
            return None
        from .corner_rotation import rotation_stop_requested

        if rotation_stop_requested(self.g, self.path):
            return None
        covered = list(self._covered_topics(state))
        if isinstance(report, dict):
            topic = report.get('topic')
            if topic:
                # Mirror the covered list the serial loop would pass: the
                # current segment is already known before it finishes playing.
                covered.append(covered_entry(topic, report.get('text', '')))
        fallback_text = self._fallback_text(state, index)
        if not fallback_text.strip():
            return None
        box = {}
        cancel = threading.Event()

        def run():
            try:
                box['item'] = self._generate_narration_text(
                    index, covered, fallback_text, cancel=cancel)
            except BaseException as exc:
                # A prefetch must never surface as an unhandled thread error;
                # the main thread falls back to synchronous generation.
                box['error'] = _safe_detail(exc)

        thread = threading.Thread(target=run, name=f'paper-corner-prefetch-{index}', daemon=True)
        thread.start()
        return {'index': index, 'thread': thread, 'box': box,
                'fallback_text': fallback_text, 'cancel': cancel}

    def _consume_prefetch(self, state, prefetch):
        """Wait for a prefetched slot while refreshing corner liveness.

        The wait is bounded by the generation's own retry budget plus slack.
        On expiry the worker is abandoned (daemon thread, already past every
        provider timeout) and the deterministic fallback is used instead of
        paying for another AI attempt.
        """
        thread = prefetch['thread']
        deadline = (self.clock() + NARRATION_AI_RETRIES * (self.script_timeout + 60)
                    + PREFETCH_WAIT_GRACE_S)
        while thread.is_alive():
            if self.clock() >= deadline:
                # Stop the worker before its next retry and remember it so no
                # new AI work starts until this one has actually exited.
                prefetch['cancel'].set()
                self._stale_prefetch = prefetch
                return self._fallback_item(prefetch['index'], prefetch['fallback_text'],
                                           failure='prefetch-timeout')
            state['last_progress_at'] = self.clock()
            self._refresh_paper_flag(state)
            self.save(state)
            self.sleep(SPEECH_DRAIN_POLL_S)
        item = prefetch['box'].get('item')
        return item if isinstance(item, dict) else None

    def tick(self):
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import CornerRotationManager
            return CornerRotationManager(self.g).tick()["status"]
        if not self.enabled:
            return 'disabled'
        self._require_outputs()
        return self._with_guard(self._tick_guarded)

    def _require_outputs(self):
        if not all((self.g.trading.paper_worker_enabled, self.g.trading.notifications_enabled,
                    self.g.trading.notification_speech_enabled)):
            raise ValueError('paper corner requires enabled paper worker and outputs')

    def _with_guard(self, fn):
        self.tick_guard_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.tick_guard_path.parent, 0o700)
        guard = self.tick_guard_path.open('a+', encoding='utf-8')
        try:
            try:
                fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'already-running'
            try:
                return fn()
            finally:
                fcntl.flock(guard.fileno(), fcntl.LOCK_UN)
        finally:
            guard.close()

    def start(self):
        """Start the PAPER view immediately (operator/manual test).

        Bypasses the schedule and the program boundary. The switch still goes
        through the coordinator, so a running match is never cut mid-game.
        """
        self._require_outputs()
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import run_manual
            return run_manual(self.g, self, [PAPER_VIEW_NAME])
        return self._with_guard(self._start_locked)

    def _prewarm_script(self, state) -> None:
        """Prepare the finite fallback narration while waiting for a boundary.

        Base implementation is a no-op; FastPaperCornerManager installs the
        deterministic fallback set during the wait so the corner can speak
        immediately after the switch even if the first AI generation is slow.
        """
        return None

    def run_rotation(self, request_id):
        """Identity-preserving common rotation execution, without the daily gate."""
        self._require_outputs()
        self.delivery_scope = f'corner-rotation:{request_id}'
        def run():
            state = self._read_state()
            if state.get('rotation_request_id') == request_id:
                if state.get('status') == 'completed':
                    return 'completed'
                if state.get('status') == 'restoring':
                    return self._restore_locked(state)
                if state.get('status') in ('starting', 'active'):
                    return self._run_locked(state)
                raise PaperCornerError('rotation execution requires recovery')
            if state.get('status', 'idle') not in ('idle', 'completed', 'interrupted'):
                raise PaperCornerError('rotation execution owner mismatch')
            return self._start_locked(rotation_request_id=request_id)
        return self._with_guard(run)

    def _start_locked(self, rotation_request_id=None):
        state = self._read_state()
        if state.get('status') in ('starting', 'active'):
            return 'already-active'
        if state.get('status') in ('failed', 'restoring'):
            previous = state.get('previous_game')
            # A failed run whose display is already back at the previous game
            # has nothing left to restore. An operator/manual start must then
            # actually start instead of no-oping on the stale failure.
            already_home = (
                state.get('status') == 'failed'
                and previous is not None
                and self._active_game() == previous
            )
            if not already_home:
                return self._restore_locked(state)
        state = {
            'status': 'starting',
            'narration_schema': NARRATION_SCHEMA,
            'delivery_scope': self.delivery_scope,
            'date': dt.datetime.fromtimestamp(self.clock(), self.tz).date().isoformat(),
            'previous_game': self._active_game(),
            'requested_at': self.clock(),
        }
        if rotation_request_id is not None:
            canonical, _ = self.store.canonical.load()
            if canonical.get('phase') not in ('idle', 'ready', 'draining'):
                raise PaperCornerError('rotation canonical requires recovery')
            active = canonical.get('active') or {}
            state['previous_game'] = active.get('game')
            if state['previous_game'] == PAPER_VIEW_NAME:
                raise PaperCornerError('rotation target already owned by another execution')
            state.update(rotation_request_id=rotation_request_id,
                         switch_request_id=rotation_request_id, live_eligible=False)
        self.save(state)
        try:
            # Manual/operator start: prepare the finite fallback before the
            # display switches, so narration can begin immediately. AI segments
            # are generated one at a time after the switch.
            self._ensure_fallback_script(state)
        except Exception:
            pass
        return self._run_locked(state)

    def stop(self):
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import stop_manual
            return stop_manual(self.g, self, lambda: self._with_guard(self._stop_locked))
        return self._with_guard(self._stop_locked)

    def _stop_locked(self):
        state = self._read_state()
        if state.get('status') not in ('starting', 'active', 'failed', 'restoring'):
            return 'not-active'
        return self._restore_locked(state)

    def _tick_guarded(self):
        now = dt.datetime.fromtimestamp(self.clock(), self.tz)
        end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)
        deadline = end_of_day.timestamp()
        # Record the boundary request outside the program slot so a corner
        # waiting on its boundary never blocks a ready corner.
        state = json.loads(self.path.read_text()) if self.path.exists() else {}
        status = state.get('status')
        requested_at = None
        wait_boundary = False
        if status == 'waiting':
            if state.get('date') != now.date().isoformat():
                # A previous day's request that never reached a boundary;
                # never fire it late.
                self.save({'status': 'idle', 'date': None})
                return 'expired'
            requested_at = state.get('requested_at')
            if isinstance(requested_at, bool) or not isinstance(requested_at, (int, float)):
                requested_at = self.clock()
                state['requested_at'] = requested_at
                self.save(state)
            wait_boundary = True
        elif status not in ('starting', 'active', 'failed', 'restoring'):
            if now.hour < self.hour or state.get('date') == now.date().isoformat():
                return 'not-due'
            requested_at = self.clock()
            state = {'status': 'waiting', 'date': now.date().isoformat(),
                     'requested_at': requested_at, 'narration_schema': NARRATION_SCHEMA,
                     'delivery_scope': self.delivery_scope, 'display_mode': 'paper'}
            self.save(state)
            wait_boundary = True
        if wait_boundary and state.get('status') == 'waiting':
            # Still waiting on the match boundary: use the idle time to get
            # scripts ready, so the corner narrates from the first minute.
            self._prewarm_script(state)
        try:
            with program_slot(
                self.g,
                self.path,
                requested_at=requested_at if requested_at is not None else self.clock(),
                wait_deadline_ts=deadline,
                wait_boundary=wait_boundary,
                sleep=self.sleep,
                now=self.clock,
            ) as root:
                return self._tick_locked(root, now)
        except CornerWaitExpired:
            return 'expired'

    def _active_game(self) -> str | None:
        from .game_switch import GameSwitchError

        try:
            state, _missing = self.store.canonical.load()
        except (OSError, ValueError, GameSwitchError) as exc:
            # Corrupt/unreadable canonical fails closed downstream; record
            # the cause where the next save can see it instead of silencing.
            self._active_game_error = str(exc)[:120]
            return None
        if state.get("phase") != "ready":
            return None
        active = state.get("active")
        if not isinstance(active, dict) or not isinstance(active.get("game"), str):
            return None
        return active["game"]

    @staticmethod
    def _require_success(result, action: str) -> None:
        if getattr(result, "status", None) != "succeeded":
            detail = (
                getattr(result, "detail", None)
                or getattr(result, "error_code", None)
                or "unknown"
            )
            raise PaperCornerError(f"{action} に失敗しました: {detail}")

    @staticmethod
    def _invoke_transition(method, target=None, *, request_id=None):
        try:
            parameters = inspect.signature(method).parameters.values()
            accepts_request_id = any(
                parameter.name == "request_id"
                or parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_request_id = True
        kwargs = {"request_id": request_id} if request_id is not None and accepts_request_id else {}
        return method(target, **kwargs) if target is not None else method(**kwargs)

    @staticmethod
    def _is_queued(result) -> bool:
        return getattr(result, "status", None) in {"queued", "in_progress", "busy"}

    def _restore_locked(self, state) -> str:
        """Hand the display back. Never kills a game the view did not displace.

        Returns the terminal result string ('completed' or 'failed').
        """
        if state.get('status') in ('active', 'restoring'):
            from .corner_ownership import verify_runtime
            verify_runtime(self.store, state, PAPER_VIEW_NAME)
        previous = state.get('previous_game')
        current = self._active_game()
        if current is not None and current != PAPER_VIEW_NAME and current != previous:
            # The operator moved on mid-corner; do not yank their game back.
            write_presentation(self.presentation, 'compact', now=self.clock())
            state.update(status='completed', completed_at=self.clock(),
                         last_error=None,
                         detail='operator switched during corner; restore skipped')
            self._clear_paper_flag()
            self.save(state)
            return 'completed'
        if previous is not None and current == previous:
            # Already home (manual recovery or idempotent retry).
            write_presentation(self.presentation, 'compact', now=self.clock())
            self._announce_stream_restore(previous)
            state.update(status='completed', completed_at=self.clock(), last_error=None)
            self._clear_paper_flag()
            self.save(state)
            return 'completed'
        if previous is None and current is not None and current != PAPER_VIEW_NAME:
            # No evidence the view ever started (legacy active state):
            # never stop the user's live game.
            write_presentation(self.presentation, 'compact', now=self.clock())
            state.update(status='completed', completed_at=self.clock(), last_error=None,
                         detail='no view session evidence; live game left running')
            self._clear_paper_flag()
            self.save(state)
            return 'completed'
        # Restoring: hand the display back to the previous game first,
        # then fall back to compact notifications. A failed restore stays
        # failed (never silently completed) so the next tick retries it.
        state['status'] = 'restoring'
        request_id = state.get('switch_request_id')
        if not isinstance(request_id, str):
            request_id = new_request_id()
            state['switch_request_id'] = request_id
        self.save(state)
        try:
            if previous is None:
                result = self._invoke_transition(self.coordinator.stop, request_id=request_id)
                if self._is_queued(result):
                    state['switch_status'] = getattr(result, 'status', 'queued')
                    self.save(state)
                    return 'queued'
                self._require_success(result, 'program view stop')
            elif previous == PAPER_VIEW_NAME:
                pass
            else:
                result = self._invoke_transition(
                    self.coordinator.switch, previous, request_id=request_id
                )
                if self._is_queued(result):
                    state['switch_status'] = getattr(result, 'status', 'queued')
                    self.save(state)
                    return 'queued'
                self._require_success(result, f'program view->{previous} restore')
            self._announce_stream_restore(previous)
        except PaperCornerError as exc:
            state.update(status='failed', completed_at=self.clock(), last_error=str(exc)[:240])
            self._clear_paper_flag()
            self.save(state)
            return 'failed'
        # Restore compact even when completion output is temporarily unavailable.
        write_presentation(self.presentation, 'compact', now=self.clock())
        self.deliver(state, 'end', self._end_text(state))
        state.pop('switch_request_id', None)
        state.pop('switch_status', None)
        state.update(status='completed', completed_at=self.clock(), last_error=None)
        self._clear_paper_flag()
        self.save(state)
        return 'completed'

    def _read_state(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _tick_locked(self, root, now):
        state = self._read_state()
        if state.get('status') in ('failed', 'restoring'):
            # A failed restore (or a crash inside one) retries on the
            # next tick instead of going quiet for the rest of the day.
            return self._restore_locked(state)
        if state.get('status') not in ('waiting', 'starting', 'active'):
            if now.hour < self.hour or state.get('date') == now.date().isoformat():
                return 'not-due'
            state = {'status': 'waiting', 'date': now.date().isoformat(),
                     'requested_at': self.clock(), 'narration_schema': NARRATION_SCHEMA,
                     'delivery_scope': self.delivery_scope, 'display_mode': 'paper'}
            self.save(state)
        if state['status'] == 'waiting':
            # A legacy waiting request has emitted no narration yet; it can
            # safely take the new format before the view switch.
            if state.get('narration_schema') != NARRATION_SCHEMA:
                reports = state.get('reports')
                narrated = isinstance(reports, dict) and any(
                    str(key).startswith(('ai:', 'fallback:', 'script:')) for key in reports
                )
                if not narrated and not state.get('narration_seq'):
                    state['narration_schema'] = NARRATION_SCHEMA
            state['status'] = 'starting'
            self.save(state)
        return self._run_locked(state)

    def _run_locked(self, state):
        if state.get('narration_schema') != NARRATION_SCHEMA:
            # Legacy active/starting runs may already have spoken arbitrary AI
            # topics. They cannot be mapped to the fixed slots without
            # duplicate audio. Drain what they queued, then restore safely.
            state['legacy_narration_migration'] = 'restore-after-drain'
            state['end_reason'] = 'legacy-state'
            self.save(state)
            if not self._wait_for_speech(state):
                return 'pending'
            return self._restore_locked(state)
        if state['status'] == 'starting':
            # M1: record the return target once. Re-entering starting
            # after a crash must not overwrite it with the view itself.
            if 'previous_game' not in state:
                previous = self._active_game()
                state['previous_game'] = previous
                self.save(state)
            else:
                previous = state.get('previous_game')
            request_id = state.get('switch_request_id')
            if not isinstance(request_id, str):
                request_id = new_request_id()
                state['switch_request_id'] = request_id
                self.save(state)
            if previous is None:
                result = self._invoke_transition(
                    self.coordinator.start, PAPER_VIEW_NAME, request_id=request_id
                )
            elif previous == PAPER_VIEW_NAME:
                result = None
            else:
                # The match runs to its boundary first (repo rule: never
                # kill a match mid-game). Tell viewers the switch is
                # pending so the continuing game is not confusing.
                self.announce(state, 'switch-notice',
                              'まもなくPAPER・暗号資産コーナーのため、試合終了後に画面を切り替えます。')
                result = self._invoke_transition(
                    self.coordinator.switch, PAPER_VIEW_NAME, request_id=request_id
                )
            if result is not None and self._is_queued(result):
                state['switch_status'] = getattr(result, 'status', 'queued')
                self.save(state)
                return 'queued'
            if result is not None:
                self._require_success(result, f'{previous or "(none)"}->program view switch')
            state.pop('switch_request_id', None)
            state.pop('switch_status', None)
            # Post-commit stop verification: the displaced game must be
            # gone from canonical. A mismatch fails (and retries) instead
            # of silently showing the dashboard over a live game.
            committed = self._active_game()
            if committed is not None and committed != PAPER_VIEW_NAME:
                raise PaperCornerError(
                    f"切替後に旧ゲームが残っています: {committed}")
            self._announce_stream_paper()
            self.announce(state, 'opening', self.opening_text())
            write_presentation(self.presentation, 'detailed', now=self.clock())
            started = self.clock()
            state.update(status='active', started_at=started, last_progress_at=started,
                     display_mode='paper')
            self.save(state)
            self._record_live_session_and_refresh_fallback(state)
            try:
                # Narration is an add-on; a fallback-generation failure must not
                # abort the switch. An empty fallback set still ends cleanly.
                self._ensure_fallback_script(state)
            except Exception as exc:
                state['fallback_error'] = _safe_detail(exc)
                state.setdefault('fallback_segments', {})
                self.save(state)
        elif state.get('status') == 'active':
            from .corner_ownership import verify_runtime
            verify_runtime(self.store, state, PAPER_VIEW_NAME)
            write_presentation(self.presentation, 'detailed', now=self.clock())
            if state.get('live_fallback_started_at') != state.get('started_at'):
                self._record_live_session_and_refresh_fallback(state)
        if state.get('status') == 'active':
            # Tell the Soren radio a program view is showing (also heals a
            # flag lost to a crash mid-corner).
            self._refresh_paper_flag(state)

        # Persist each slot's text before sending it. Its queue ACK and audio
        # drain are separate durable states; a restart resumes the same slot.
        from .trading.corner_script import SEGMENT_KEYS, covered_entry
        # M2 (Issue #2454): capture the generation-time boundary (last fill in
        # the interval) once per corner run so the cursor advances to exactly
        # the population that was explained (no silent skip of late arrivals).
        if "live_interval_last_fill" not in state:
            try:
                from .trading.live.ledger import LiveLedger
                from .trading.live.paths import live_layout
                from .trading.live import views as _live_views

                _layout = live_layout(self.trading_dir.parent)
                if _layout.ledger_path.is_file():
                    _live_ledger = LiveLedger.open_readonly(_layout)
                    try:
                        _live_fills = _live_views.all_fills(_live_ledger)
                    finally:
                        _live_ledger.close()
                    if _live_fills:
                        _last_live = max(
                            _live_fills,
                            key=lambda fill: _live_views._fill_order(fill.fill_id, float(fill.executed_at)),
                        )
                        state["live_interval_last_fill"] = [
                            float(_last_live.executed_at), str(_last_live.fill_id)
                        ]
                    else:
                        state["live_interval_last_fill"] = None
                else:
                    state["live_interval_last_fill"] = None
                self.save(state)
            except Exception:
                state["live_interval_last_fill"] = None
                self.save(state)
        if "interval_last_fill" not in state:
            try:
                from .trading.corner_interval import (
                    get_cursor as _ci_get_cursor,
                    fills_in_interval as _ci_fills_in_interval,
                )

                _db_path = self.trading_dir / "paper.sqlite3"
                _cursor_before = _ci_get_cursor(_db_path, "paper")
                _interval_fills = _ci_fills_in_interval(
                    _db_path, _cursor_before, now=self.clock()
                )
                if _interval_fills:
                    _last = _interval_fills[-1]
                    state["interval_last_fill"] = [
                        float(str(_last["filled_at"])),
                        str(_last["fill_id"]),
                    ]
                else:
                    state["interval_last_fill"] = None
                self.save(state)
            except Exception:
                state["interval_last_fill"] = None
                self.save(state)
        pending = None
        for index, slot in enumerate(SEGMENT_KEYS, start=1):
            from .corner_rotation import clear_rotation_stop_request, rotation_stop_requested
            if rotation_stop_requested(self.g, self.path):
                result = self._restore_locked(state)
                if result == 'completed':
                    clear_rotation_stop_request(self.g, self.path)
                return result
            key = f'script:{index}'
            report = state.get('reports', {}).get(key)
            if report is not None and (not isinstance(report, dict) or report.get('slot') != slot):
                raise PaperCornerError(f'narration state slot mismatch: {key}')
            if isinstance(report, dict) and report.get('drained'):
                continue
            item = None
            if pending is not None and pending['index'] == index:
                # Generated in the background while the previous segment played.
                item = self._consume_prefetch(state, pending)
                pending = None
                if item is not None:
                    item = self._record_narration_item(state, index, item)
            if item is None:
                stale = self._stale_prefetch
                if stale is not None and stale['thread'].is_alive():
                    # An abandoned worker still holds a provider call; use the
                    # deterministic fallback instead of overlapping AI work.
                    item = self._record_narration_item(
                        state, index,
                        self._fallback_item(index, self._fallback_text(state, index),
                                            failure='prefetch-busy'))
                else:
                    self._stale_prefetch = None
                    item = self._next_narration_item(state, index)
            if report is None:
                report = {'slot': slot, 'text': item['text'],
                          'topic': item.get('topic', ''), 'source': item['source'],
                          'overlay': False, 'speech': False, 'drained': False}
                if item.get('generation_model'):
                    report['generation_model'] = item['generation_model']
                state.setdefault('reports', {})[key] = report
                self.save(state)
            state['display_mode'] = 'live' if slot == 'live' else 'paper'
            if slot == 'live':
                try:
                    from .trading.dashboard_live_snapshot import build_live_dashboard_snapshot
                    from .trading.session_comparison import update_live_session_history

                    _live_snapshot = build_live_dashboard_snapshot(self.trading_dir, now=self.clock())
                    if _live_snapshot.get('available'):
                        update_live_session_history(
                            self.trading_dir, state, _live_snapshot.get('performance') or {},
                            now=self.clock(),
                        )
                except Exception:
                    pass
            self.save(state)
            self.announce(state, key, item['text'])
            # Generate the next slot while this segment plays so generation
            # and speech overlap instead of serialising. The worker only
            # computes text; it is consumed at the top of the next iteration.
            pending = self._start_prefetch(state, index + 1, report)
            if not self._wait_for_speech(state):
                if pending is not None:
                    pending['cancel'].set()
                    self._stale_prefetch = pending
                pending = None
                return 'pending'
            report['drained'] = True
            if not (slot == 'live' and index == len(SEGMENT_KEYS)):
                state['display_mode'] = 'paper'
            topic = report.get('topic')
            if topic:
                covered = self._covered_topics(state)
                covered.append(covered_entry(topic, report['text']))
                state['covered_topics'] = covered
            state['last_progress_at'] = self.clock()
            self._refresh_paper_flag(state)
            self.save(state)
        state['end_reason'] = 'all-slots-drained'
        if state.get('ai_failure_reason'):
            state['end_detail'] = str(state['ai_failure_reason'])[:240]
        self.save(state)
        # M2 (Issue #2454): advance the explanation boundary cursor only after
        # the full explanation (all slots) is durably saved AND successful
        # (fail-closed: a failed explanation never advances the cursor).
        # Use the generation-time boundary stored in state, not a recompute.
        _boundary = state.get("interval_last_fill")
        self._advance_interval_cursor(state, "paper", _boundary)
        _live_boundary = state.get("live_interval_last_fill")
        self._advance_interval_cursor(state, "live", _live_boundary)
        try:
            from .trading.dashboard_live_snapshot import build_live_dashboard_snapshot
            from .trading.session_comparison import update_live_session_history

            _live_snapshot = build_live_dashboard_snapshot(self.trading_dir, now=self.clock())
            if _live_snapshot.get("available"):
                update_live_session_history(
                    self.trading_dir, state, _live_snapshot.get("performance") or {},
                    now=self.clock(),
                )
        except Exception:
            pass
        # Clean up the stored boundary.
        state.pop("interval_last_fill", None)
        state.pop("live_interval_last_fill", None)
        self.save(state)
        # Preserve the existing final queue monitor as the last restore gate.
        if not self._wait_for_speech(state):
            return 'pending'
        # The final LIVE narration is drained here. Return the dashboard to
        # PAPER before the restore path switches the broadcast view back.
        state['display_mode'] = 'paper'
        self.save(state)
        return self._restore_locked(state)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', type=Path)
    parser.add_argument('command', choices=['tick', 'status'])
    args = parser.parse_args(argv)
    manager = PaperCornerManager(load_global(Path(__file__).resolve().parents[2], args.config))
    if args.command == 'status':
        print(manager.path.read_text() if manager.path.exists() else '{}')
    else:
        print(manager.tick())
        guard = ensure_trading_window(manager.g)
        if guard in ('created', 'recreated'):
            print(f'trading window {guard}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
