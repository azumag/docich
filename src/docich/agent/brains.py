"""Brain implementations: the observe/act boundary (architecture.md §6).

A brain only needs to implement `decide(obs) -> list[Action]`. `CommandBrain`
delegates to an external process (stateless, spawned fresh every cycle);
`RandomBrain` is a wiring-test/demo generator with no external dependency.
"""
from __future__ import annotations

import atexit
import json
import hashlib
import os
import select
import threading
import random
import shlex
import subprocess
import sys
import time
from copy import deepcopy

from .. import procs
from ..hanjuku_family import is_hanjuku, module
from . import telemetry as telemetry_mod
from ..actions import Action, ActionError, extract_json, parse_actions
from ..adapters import AdapterError, Observation
from ..config import GameConfig, GlobalConfig


class CommandBrain:
    """Runs `game.agent.command` fresh every cycle: stdin=Observation JSON,
    stdout=Action JSON (architecture.md §6). No memory across cycles is kept
    by docich; that is the brain script's own responsibility."""

    def __init__(self, g: GlobalConfig, game: GameConfig):
        self.g = g
        self.game = game
        self.cmd = self._resolve_command(game.agent.command)
        self.observation_interval_ms = None
        self._worker = None
        atexit.register(self._kill_worker)

    @staticmethod
    def _resolve_command(command) -> list[str]:
        if isinstance(command, str) and command.strip():
            return shlex.split(command)
        if isinstance(command, list) and command:
            return [str(c) for c in command]
        raise AdapterError("[agent] brain='command' には command の設定が必要です")

    def _serve_capable(self) -> bool:
        return (is_hanjuku(self.game)
                and self.game.raw.get("hanjuku", {}).get("script_bot") is True)

    def _kill_worker(self):
        worker = self._worker
        self._worker = None
        if worker is None:
            return
        for stream in (worker.stdin, worker.stdout, worker.stderr):
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        try:
            worker.kill()
        except OSError:
            pass
        try:
            worker.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass

    def _ensure_worker(self):
        worker = self._worker
        if worker is not None and worker.poll() is None:
            return worker
        self._kill_worker()
        try:
            telemetry_mod.active().count("brain_spawns")
            worker = subprocess.Popen(
                [*self.cmd, "--serve"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(self.g.repo_root), text=True, bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"})
        except OSError as exc:
            print(f"docich: 警告: brain ワーカーの起動に失敗しました ({self.game.name}): {exc}",
                  file=sys.stderr)
            return None
        drop_tag = module(self.game, "hanjuku.state_budget").DROP_LOG_TAG
        stderr_lines = worker.stderr

        def pump():
            try:
                for line in stderr_lines:
                    if drop_tag in line:
                        print(line, end="", file=sys.stderr, flush=True)
            except (OSError, ValueError):
                pass

        threading.Thread(target=pump, daemon=True).start()
        self._worker = worker
        return worker

    def _serve_decide(self, obs: Observation) -> list[Action]:
        timeout = self.g.agent.brain_timeout_s
        for _attempt in range(2):
            worker = self._ensure_worker()
            if worker is None:
                return []
            try:
                # The worker reads one JSON object per line; send a compact
                # single-line payload so embedded newlines can never split it.
                worker.stdin.write(json.dumps(
                    json.loads(obs.to_json()),
                    separators=(",", ":"), ensure_ascii=False) + "\n")
                worker.stdin.flush()
                ready, _w, _x = select.select([worker.stdout], [], [], timeout)
                if not ready:
                    print(f"docich: 警告: brain ワーカーがタイムアウトしました ({self.game.name})",
                          file=sys.stderr)
                    self._kill_worker()
                    continue
                line = worker.stdout.readline()
                if not line:
                    # Worker recycled itself at a month/chapter/deploy boundary
                    # (or crashed); a fresh one starts on the next observation.
                    self._kill_worker()
                    continue
                actions = parse_actions(line)
                payload = json.loads(line)
                interval = payload.get("observation_interval_ms") if isinstance(payload, dict) else None
                if type(interval) is int and 200 <= interval <= 1500:
                    self.observation_interval_ms = interval
                return actions
            except (OSError, ValueError) as exc:
                print(f"docich: 警告: brain ワーカー通信に失敗しました ({self.game.name}): {exc}",
                      file=sys.stderr)
                self._kill_worker()
                continue
            except ActionError as exc:
                print(f"docich: 警告: brain の出力を解析できませんでした ({self.game.name}): {exc}",
                      file=sys.stderr)
                self._kill_worker()
                continue
        return []

    def close(self):
        self._kill_worker()

    def decide(self, obs: Observation) -> list[Action]:
        # Never carry a fast cadence across an error or a non-melee response.
        self.observation_interval_ms = None
        env_extra = None
        if self.game.name == "moon-buggy":
            from ..moon_buggy_ab import MoonBuggyABError, active_path, read_experiment

            selected_path = ""
            experiment_id = ""
            match_index = ""
            try:
                experiment = read_experiment(self.g.state_dir)
            except MoonBuggyABError:
                # A malformed pending experiment must fail closed in the brain.
                selected_path = str(active_path(self.g.state_dir))
            else:
                if experiment and experiment["status"] == "running":
                    selected_path = str(active_path(self.g.state_dir))
                    experiment_id = experiment["experiment_id"]
                    match_index = str(len(experiment["results"]))
                elif experiment is None:
                    # If the state record disappears while a snapshot remains,
                    # do not silently fall back to mutable live weights.
                    active = active_path(self.g.state_dir)
                    if active.is_symlink() or active.exists():
                        selected_path = str(active)
            env_extra = {
                "DOCICH_MOON_BUGGY_AB_ACTIVE": selected_path,
                "DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID": experiment_id,
                "DOCICH_MOON_BUGGY_AB_MATCH_INDEX": match_index,
            }
        if self._serve_capable():
            return self._serve_decide(obs)
        try:
            telemetry_mod.active().count("brain_spawns")
            result = procs.run(
                self.cmd,
                env_extra=env_extra,
                timeout=self.g.agent.brain_timeout_s,
                input=obs.to_json(),
                # tmux セッションの cwd に依存せず、brain の相対パス参照
                # (例: "brains/hanjuku/brain.py") を安定させる (hanjuku_brain.md §1)。
                cwd=str(self.g.repo_root),
            )
        except subprocess.TimeoutExpired:
            print(f"docich: 警告: brain がタイムアウトしました ({self.game.name})", file=sys.stderr)
            return []
        except OSError as exc:
            print(f"docich: 警告: brain の起動に失敗しました ({self.game.name}): {exc}", file=sys.stderr)
            return []

        if result.returncode != 0:
            print(
                f"docich: 警告: brain が異常終了しました ({self.game.name}, "
                f"code={result.returncode}): {result.stderr.strip()}",
                file=sys.stderr,
            )
            return []

        # #4422: the hanjuku bot reports every dropped cache on stderr. A
        # successful command used to discard that stream, so a vanished
        # status cache could never be attributed to compaction vs. a run
        # identity reset from the parent's log. Forward only the tagged lines;
        # the rest of the bot's stderr stays captured as before.
        if is_hanjuku(self.game):
            # Same module name under both packages.
            DROP_LOG_TAG = module(self.game, "hanjuku.state_budget").DROP_LOG_TAG
            for line in (result.stderr or "").splitlines():
                if DROP_LOG_TAG in line:
                    print(line, file=sys.stderr, flush=True)

        try:
            actions = parse_actions(result.stdout)
            if is_hanjuku(self.game) and self.game.raw.get("hanjuku", {}).get("script_bot") is True:
                payload = json.loads(extract_json(result.stdout))
                interval = payload.get("observation_interval_ms") if isinstance(payload, dict) else None
                if type(interval) is int and 200 <= interval <= 1500:
                    self.observation_interval_ms = interval
            return actions
        except ActionError as exc:
            print(
                f"docich: 警告: brain の出力を解析できませんでした ({self.game.name}): {exc}",
                file=sys.stderr,
            )
            return []


class RandomBrain:
    """Random action generator for wiring tests / demos (architecture.md §6).
    The action space depends on the adapter kind reported in the Observation."""

    def __init__(self, g: GlobalConfig, game: GameConfig):
        self.g = g
        self.game = game

    def decide(self, obs: Observation) -> list[Action]:
        if obs.adapter == "retroarch":
            button = random.choice(["up", "down", "left", "right", "a", "b"])
            return [Action(type="pad", buttons=[button], hold_ms=120)]
        if obs.adapter == "cli":
            text = random.choice(["h", "j", "k", "l"])
            return [Action(type="text", text=text)]
        # browser (および未知の adapter) は待機のみ
        return [Action(type="wait", ms=500)]


def _pane_cursor(meta) -> tuple[int, int] | None:
    """Coerce the CLI adapter's pane cursor, the only reviewed multi-'@' tiebreak."""
    cursor = meta.get("pane_cursor") if isinstance(meta, dict) else None
    if isinstance(cursor, (tuple, list)) and len(cursor) == 2:
        cx, cy = cursor
        if type(cx) is int and type(cy) is int and cx >= 0 and cy >= 0:
            return (cx, cy)
    return None


class NethackPolicyBrain:
    """Layered CLI NetHack brain with observational sidecars.

    Gameplay actions come from the reviewed deterministic policy and progress
    resolver (one observed-context-checked key). When that path holds and the
    intent is not prompt_decision, one strategist action from P3e advisory may
    be sent instead: an approved proposal. Such an action is re-validated
    against the exact frame before sending. P4a observation shadow and P5e
    candidate shadow stay observational only.
    """

    _STALL_HOLD_REPEAT_THRESHOLD = 10
    # A stall line prints once per unchanged-frame fingerprint, so a slow
    # capture can scroll it out of the agent pane tail before any diagnostics
    # capture (#2271: 14-28 zero-action lines, no stall line visible). Re-emit
    # the same bounded line on a streak of zero-action decisions regardless of
    # fingerprint changes, so a live tail keeps showing WHICH hold is stuck.
    _STALL_HOLD_REEMIT_EVERY = 20

    def __init__(self, g: GlobalConfig, game: GameConfig):
        if game.name != "nethack" or game.adapter != "cli":
            raise AdapterError("brain='nethack' はCLI NetHack専用です")
        from ..nethack_advisory import NethackAdvisoryController
        from ..nethack_candidate_shadow import (
            NethackCandidateShadowController,
            NethackCandidateShadowError,
        )
        from ..nethack_policy import NethackLayeredPolicy
        from ..nethack_shadow import NethackShadowController

        self.g = g
        self.game = game
        raw = game.raw.get("cli", {}) if isinstance(game.raw, dict) else {}
        self.cols = int(raw.get("cols", 80)) if isinstance(raw, dict) else 80
        self.rows = int(raw.get("rows", 24)) if isinstance(raw, dict) else 24
        self.policy = NethackLayeredPolicy()
        from ..nethack_progress import NethackProgressResolver
        self.progress = NethackProgressResolver()
        self.last_progress_decision = None
        self._action_plan = None
        self._progress_trace_plan = None
        self._progress_trace_error_logged = False
        self._last_progress_hold = None
        self._last_progress_hold_at = 0.0
        self._stall_hold_fingerprint = None
        self._stall_hold_repeats = 0
        self._stall_hold_reported = False
        self._hold_streak = 0
        self._plan_reject_streak = 0
        self._unusable_streak = 0
        self._action_validated = False
        self._advisory_action_plan = False
        self._startup_checkpoint = None
        self.last_decision = None
        self.last_shadow = None
        self.last_advisory = None
        self.last_candidate_shadow = None
        self.progress_store = None
        try:
            from ..nethack_run import NethackRunStore

            self.progress_store = NethackRunStore.from_global(g)
        except Exception:
            # Progress evidence is optional and must never block game control.
            self.progress_store = None
        from ..nethack_narration import NethackNarrator, enabled_flag, runtime_table
        from ..nethack_startup import NethackStartup

        try:
            self.startup = NethackStartup(enabled=enabled_flag(runtime_table(game, "startup")))
            self.narrator = NethackNarrator(g, game)
            self.shadow = NethackShadowController(g, game)
            self.advisory = NethackAdvisoryController(g, game)
            self.candidate_shadow = NethackCandidateShadowController(g, game)
        except (ValueError, NethackCandidateShadowError) as exc:
            raise AdapterError(f"NetHack sidecar設定が不正です: {exc}") from exc

    def decide(self, obs: Observation) -> list[Action]:
        self.discard_action_plan()
        if obs.adapter != "cli" or obs.text is None:
            # An unusable observation produces the same "0 actions" line as a
            # policy hold; emit a bounded reason so diagnostics can tell them
            # apart without pane text. Rate-limited to avoid log spam.
            self._plan_reject_streak = 0
            self._unusable_streak += 1
            if self._unusable_streak == 1 or self._unusable_streak % 20 == 0:
                print(
                    "[nethack-brain] hold=observation_unusable "
                    f"streak={self._unusable_streak} "
                    f"adapter_is_cli={obs.adapter == 'cli'} "
                    f"text_present={obs.text is not None}",
                    file=sys.stderr,
                )
            return []
        self._unusable_streak = 0
        from ..nethack_observation import normalize_tty
        # The CLI adapter reports the pane cursor for NetHack frames; it only
        # ever disambiguates multiple '@' glyphs (see normalize_tty).  Coerce
        # defensively: meta can arrive as a JSON list from a serialized obs.
        pane_cursor = _pane_cursor(obs.meta)
        normalized = normalize_tty(
            obs.text, cols=self.cols, rows=self.rows, pane_cursor=pane_cursor
        )
        startup_before = dict(self.startup.__dict__)
        startup_actions = self.startup.consider(normalized)
        if startup_actions is not None:
            if startup_actions:
                self._reset_repeated_hold()
                self._action_plan = (normalized, deepcopy(startup_actions), None)
                self._startup_checkpoint = startup_before
            else:
                self._observe_repeated_hold(
                    normalized,
                    stage="startup",
                    intent=f"startup_{self.startup.state}",
                    resolved_intent="progress_blocked",
                )
            return startup_actions
        self.progress.observe(normalized, self.policy.explorer)
        decision = self.policy.decide(normalized)
        self.last_decision = decision
        from ..nethack_policy import assert_p3b_safe
        assert_p3b_safe(decision)
        resolved = self.progress.resolve(decision, normalized, self.policy.explorer)
        if self.last_progress_decision is None or resolved.intent != self.last_progress_decision.intent:
            # Fixed policy enums only; this is a plan, not proof of actuation
            # or turn progress. Never persist raw prompts in diagnostics.
            print(f"[nethack-progress] planned={resolved.intent}", file=sys.stderr)
        self.last_progress_decision = resolved
        production_actions = list(self.last_progress_decision.actions)
        if production_actions:
            self._reset_repeated_hold()
            self._action_plan = (normalized, deepcopy(production_actions), deepcopy(resolved))
            self._progress_trace_plan = (normalized, decision, resolved)
        else:
            self._observe_repeated_hold(
                normalized,
                stage="policy",
                intent=decision.intent,
                resolved_intent=resolved.intent,
            )
            self._record_progress_sample(
                normalized, decision, resolved, phase="hold", key=None
            )
        try:
            self.narrator.consider(normalized, decision)
        except Exception:
            # Narration can neither suppress nor invent gameplay actions.
            print("[nethack-narration] status=consider_failed", file=sys.stderr)

        # Shadow comparison deliberately happens after policy + safety guard.
        # A mismatch is telemetry only and cannot replace the TTY observation.
        try:
            self.last_shadow = self.shadow.compare(normalized)
        except Exception as exc:
            self.last_shadow = None
            print(
                f"docich: 警告: NetHack shadow observation をスキップしました: {str(exc)[:200]}",
                file=sys.stderr,
            )

        # Strategist/narration is deliberately fail-open relative to gameplay:
        # an advisory integration failure must not suppress or invent a P3b
        # action. The controller itself is defensive; this outer boundary is a
        # final containment fence around optional viewer/LLM integration.
        try:
            self.last_advisory = self.advisory.consider(obs.text, normalized, decision)
        except Exception as exc:
            self.last_advisory = None
            print(
                f"docich: 警告: NetHack strategist advisory をスキップしました: {str(exc)[:200]}",
                file=sys.stderr,
            )

        # P5e receives a copy of the already-fixed production action surface.
        # Its candidate command runs on a daemon worker, so a slow/failed
        # candidate cannot delay or replace the action returned by this call.
        try:
            self.last_candidate_shadow = self.candidate_shadow.consider(
                obs.text,
                normalized,
                decision,
                tuple(production_actions),
            )
        except Exception as exc:
            self.last_candidate_shadow = None
            print(
                f"docich: 警告: NetHack candidate shadow をスキップしました: {str(exc)[:200]}",
                file=sys.stderr,
            )
        if (not production_actions and self.last_advisory is not None and self.last_advisory.actions
                and (decision.intent != "prompt_decision" or normalized.prompt == "text")):
            # Only a held production path may use advisory keys, and only after
            # validate_action has rechecked this exact frame.
            advisory_actions = list(self.last_advisory.actions)
            self._action_plan = (normalized, deepcopy(advisory_actions), None)
            self._advisory_action_plan = True
            return advisory_actions
        return production_actions

    def _reset_repeated_hold(self) -> None:
        self._stall_hold_fingerprint = None
        self._stall_hold_repeats = 0
        self._stall_hold_reported = False
        self._hold_streak = 0

    def _observe_repeated_hold(
        self,
        obs,
        *,
        stage: str,
        intent: str,
        resolved_intent: str,
    ) -> None:
        """Report a stable no-input frame without ever inventing a recovery key.

        Emits once per unchanged-frame fingerprint at the repeat threshold, and
        then re-emits on each multiple of the streak bound so a bounded pane
        tail always carries a recent hold reason. All fields are fixed enums
        plus a frame hash; raw terminal text is never logged.
        """
        frame_hash = hashlib.sha256(obs.raw_text.encode("utf-8", "replace")).hexdigest()
        fingerprint = (
            stage,
            obs.vitals.turn,
            obs.prompt,
            intent,
            resolved_intent,
            frame_hash,
        )
        if fingerprint != self._stall_hold_fingerprint:
            self._stall_hold_fingerprint = fingerprint
            self._stall_hold_repeats = 1
            self._stall_hold_reported = False
        else:
            self._stall_hold_repeats += 1
        # The streak counts consecutive no-input decisions across fingerprints,
        # so a zero-action loop stays visible even when the frame keeps moving
        # slightly (which would suppress the once-per-fingerprint line).
        self._hold_streak += 1
        streak_reemit = (
            self._hold_streak >= self._STALL_HOLD_REEMIT_EVERY
            and self._hold_streak % self._STALL_HOLD_REEMIT_EVERY == 0
        )
        if not streak_reemit and (
            self._stall_hold_reported
            or self._stall_hold_repeats < self._STALL_HOLD_REPEAT_THRESHOLD
        ):
            return
        self._stall_hold_reported = True
        # Fixed enums/hashes only: raw prompt text never enters logs.
        print(
            "[nethack-stall] "
            f"repeated_hold={self._stall_hold_repeats} "
            f"hold_streak={self._hold_streak} "
            f"stage={stage} prompt={obs.prompt} "
            f"intent={intent} resolved={resolved_intent} "
            f"frame={frame_hash[:12]}",
            file=sys.stderr,
        )

    def _record_progress_sample(self, obs, decision, resolved, *, phase: str, key: str | None) -> None:
        """Persist bounded, public turn telemetry; raw terminal text stays transient."""
        if self.progress_store is None:
            return
        now = time.time()
        frame_hash = hashlib.sha256(obs.raw_text.encode("utf-8", "replace")).hexdigest()
        map_hash = hashlib.sha256("\n".join(obs.map_rows).encode("utf-8", "replace")).hexdigest()
        if phase == "hold":
            fingerprint = (obs.vitals.turn, decision.intent, resolved.intent, frame_hash)
            if fingerprint == self._last_progress_hold and now - self._last_progress_hold_at < 30.0:
                return
            self._last_progress_hold = fingerprint
            self._last_progress_hold_at = now
        sample = {
            "ts": now,
            "phase": phase,
            "turn": obs.vitals.turn,
            "depth": obs.vitals.dungeon_level,
            "hp": obs.vitals.hp,
            "hp_max": obs.vitals.hp_max,
            "conditions": list(obs.conditions),
            "prompt": obs.prompt,
            "player": list(obs.player) if obs.player is not None else None,
            "intent": decision.intent,
            "resolved_intent": resolved.intent,
            "key": key,
            "frame_hash": frame_hash,
            "map_hash": map_hash,
        }
        try:
            self.progress_store.append_progress_sample(sample)
        except Exception:
            if not self._progress_trace_error_logged:
                self._progress_trace_error_logged = True
                print("[nethack-progress] trace_write=failed", file=sys.stderr)

    def validate_action(self, action: Action, fresh: Observation, *, canonical=None) -> bool:
        """Called by the loop inside its send lock, with a fresh TTY capture.

        Exact normalized frame equality intentionally rejects even a changed
        message/turn, not just a changed target. ts is transport metadata and
        is not compared. No progress memory is mutated on rejection.
        """
        from ..nethack_observation import normalize_tty

        self._action_validated = False
        if self._action_plan is None or fresh.game != "nethack" or fresh.adapter != "cli" or fresh.text is None:
            return self._reject("no_plan")
        planned_obs, actions, decision = self._action_plan
        if len(actions) != 1 or action != actions[0]:
            return self._reject("plan_mismatch")
        current = normalize_tty(
            fresh.text, cols=self.cols, rows=self.rows,
            pane_cursor=_pane_cursor(fresh.meta),
        )
        if current != planned_obs:
            return self._reject("frame_changed")
        if self._advisory_action_plan or (
            decision is not None and decision.intent in {"decline_save", "cancel_text_prompt"}
        ):
            # During draining the coordinator owns S/confirmation/cancel. A
            # fresh prompt alone is NOT permission for the agent to send n,
            # Escape, or any other advisory key. Missing state (including
            # standalone unit calls) fails closed.
            if (
                not isinstance(canonical, dict)
                or canonical.get("phase") != "ready"
                or canonical.get("operation") is not None
                or canonical.get("request_id") is not None
                or not isinstance(canonical.get("active"), dict)
                or canonical["active"].get("game") != "nethack"
            ):
                return self._reject("canonical_gate")
        if decision is not None:
            self.progress.assert_action_safe(decision, current, self.policy.explorer)
        # Startup has its own reviewed answers; exact-frame equality applies
        # there too, without passing gameplay y/n semantics to the startup gate.
        self._plan_reject_streak = 0
        self._action_validated = True
        return True

    def _reject(self, reason: str) -> bool:
        """Record one bounded, enum-only plan rejection and refuse the send.

        A rejected plan returns no action to the loop, so a recurring rejection
        produces exactly the same "0 件のアクション" lines as a policy hold and
        was previously invisible (#2271). The reason is a fixed enum and the
        trace is rate-limited per rejection streak, so a stuck loop still shows
        up in a bounded pane tail without flooding it.
        """
        self._plan_reject_streak += 1
        if self._plan_reject_streak == 1 or self._plan_reject_streak % 20 == 0:
            print(
                "[nethack-plan] rejected="
                f"{reason} streak={self._plan_reject_streak}",
                file=sys.stderr,
            )
        return False

    def action_sent(self, action: Action) -> None:
        """Transport acknowledgement, never proof that NetHack advanced."""
        if self._action_plan is None or not self._action_validated:
            raise RuntimeError("NetHack action was not freshly validated")
        planned_obs, actions, decision = self._action_plan
        if action != actions[0]:
            raise RuntimeError("NetHack action changed after validation")
        if decision is not None:
            self.progress.sent(decision, planned_obs)
        trace_plan = self._progress_trace_plan
        if trace_plan is not None and decision is not None:
            trace_obs, policy_decision, resolved = trace_plan
            self._record_progress_sample(
                trace_obs,
                policy_decision,
                resolved,
                phase="sent",
                key=action.text if action.type == "text" else None,
            )
        self._startup_checkpoint = None
        self.discard_action_plan()

    def discard_action_plan(self) -> None:
        rejected_advisory_prompt = self._advisory_action_plan and not self._action_validated
        if self._startup_checkpoint is not None:
            # A startup answer rejected before transport must remain retryable.
            self.startup.__dict__.clear()
            self.startup.__dict__.update(self._startup_checkpoint)
        self._startup_checkpoint = None
        self._action_plan = None
        self._progress_trace_plan = None
        self._action_validated = False
        self._advisory_action_plan = False
        if rejected_advisory_prompt:
            # Advisory suppression must mean "this frame's key was sent", not
            # merely "a key was planned". Canonical/fresh-frame rejection is
            # pre-transport, so keep the same unchanged prompt retryable.
            self.advisory.clear_answered_prompt()


class ResolverBrain:
    """Deterministic in-process resolver (token-free).

    Parses the observation text and computes the next keys locally
    (docich.resolver); no LLM call and no subprocess per move. Strategy
    weights hot-reload from ``<state_dir>/resolver/<game>_strategy.json`` on
    mtime change, so docich.resolver.improve can promote new parameters
    without restarting the agent loop.
    """

    def __init__(self, g: GlobalConfig, game: GameConfig):
        # Imported lazily: docich.resolver imports docich.adapters, and the
        # agent package must stay importable from the adapter layer without
        # an import cycle.
        from ..resolver import resolver_policy, strategy_path

        self.g = g
        self.game = game
        self.policy = resolver_policy(game.name)
        self.strategy_file = strategy_path(g.state_dir, game.name)
        self._strategy: dict = {}
        self._strategy_mtime: int | None = -1
        self._restart_recorded = False
        self._restart_suppressed = False

    def _load_strategy(self) -> dict:
        try:
            mtime = self.strategy_file.stat().st_mtime_ns
        except OSError:
            mtime = None
        if mtime != self._strategy_mtime:
            data: dict = {}
            if mtime is not None:
                try:
                    loaded = json.loads(self.strategy_file.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except (OSError, ValueError):
                    data = {}
            self._strategy = data
            self._strategy_mtime = mtime
        return self._strategy

    def decide(self, obs: Observation) -> list[Action]:
        text = obs.text or ""
        keys = self.policy(text, self._load_strategy())
        # In BSD robots, ``y`` is both the normal up-left movement key and the
        # affirmative answer at the end-of-match prompt. Bind the draining
        # hold to the prompt itself; key value alone would freeze a live match
        # whenever the resolver's safest movement happened to be up-left.
        from ..resolver import robots

        is_restart = self.game.name == "robots" and robots.game_over(text)
        if not is_restart:
            self._restart_recorded = False
            self._restart_suppressed = False
        if keys and keys[0] == "y" and is_restart and self._draining():
            # The game-over prompt belongs to the round-boundary waiter while
            # the canonical phase is draining: answering it here would consume
            # the prompt before the waiter can ack (and record the score),
            # and the match would restart outside the guarded handover.
            # Mid-match play continues normally; only the restart is held.
            return []
        if keys and keys[0] == "y" and is_restart:
            if not self._restart_recorded:
                # The restart key is the one moment the final match score is
                # visible in the pane; record it once for the score-history
                # panel.
                self._restart_recorded = True
                self._record_match_score(text)
                self._restart_suppressed = self._match_limit_reached()
            if self._restart_suppressed:
                # Keep the end-of-match prompt on screen so the coordinator's
                # round-boundary waiter can ack it without starting an extra
                # match beyond the corner's target.
                return []
        return [Action(type="text", text=key) for key in keys]

    def _draining(self) -> bool:
        """True while a game switch is waiting for this match to end.

        Read straight from the canonical JSON (never through the coordinator
        lock: the brain must stay lock-free). Missing file = no coordinator
        activity = safe to restart as usual.
        """
        try:
            from pathlib import Path

            data = json.loads(
                (Path(self.g.state_dir) / "game_switch.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return False
        return isinstance(data, dict) and data.get("phase") == "draining"

    def _record_match_score(self, text: str) -> None:
        """Append the live match score to the per-game history (best effort)."""
        try:
            if self.game.name != "robots":
                return
            from ..resolver import scorelog
            from ..resolver.robots import score_from_text

            score = score_from_text(text)
            if isinstance(score, int):
                scorelog.record(self.g.state_dir, self.game.name, score, source="agent")
        except Exception:
            pass

    def _match_limit_reached(self) -> bool:
        """Whether the active corner already has its configured Robots matches.

        The agent runs in its own process, so the corner's persisted target
        and scorelog are the source of truth rather than an in-memory counter
        that would reset on agent repair. Outside a corner (no active retro
        state for Robots) there is no limit and the game keeps restarting.
        """
        try:
            from pathlib import Path

            from ..resolver import scorelog

            for name in ("retro_corner.json", "retro_corner_manual.json"):
                try:
                    data = json.loads(
                        (Path(self.g.state_dir) / name).read_text(encoding="utf-8")
                    )
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict) or data.get("game") != self.game.name:
                    continue
                if data.get("status") not in {"active", "starting", "restoring"}:
                    continue
                target = data.get("target_matches")
                if type(target) is not int or not 1 <= target <= 100:
                    continue
                started = scorelog.parse_timestamp(data.get("started_at"))
                if started is None:
                    return False
                try:
                    lines = scorelog.scores_path(
                        self.g.state_dir, self.game.name
                    ).read_text(encoding="utf-8").splitlines()
                except OSError:
                    return False
                count = 0
                for line in lines:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(entry, dict) or entry.get("game") != self.game.name:
                        continue
                    ts = scorelog.parse_timestamp(entry.get("ts"))
                    if ts is not None and ts >= started:
                        count += 1
                return count >= target
        except Exception:
            return False
        return False


def build_brain(g: GlobalConfig, game: GameConfig):
    kind = game.agent.brain
    if kind == "command":
        return CommandBrain(g, game)
    if kind == "random":
        return RandomBrain(g, game)
    if kind == "nethack":
        return NethackPolicyBrain(g, game)
    if kind == "resolver":
        return ResolverBrain(g, game)
    raise AdapterError(
        f"未知の brain です: {kind!r} (使用可能: command, random, nethack, resolver)"
    )
