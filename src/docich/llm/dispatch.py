"""Ordered, native provider-chain dispatch for Issue #829 PR-1."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import time
from typing import Callable

from .backoff import BackoffStore, failure_backoff_seconds, model_backoff_seconds, safe_key
from .contracts import (MAX_DIRECT_OUTPUT_TOKENS, AgentSpec, DispatchRequest, DispatchResult,
                        LlmError, ProviderResult, VALIDATOR_FAILURE_DETAILS)
from .images import image_capable, validate_images
from .locks import FileLock, LockTimeout
from .peak_hours import peak_priority_agents
from .policy import (
    DIRECT_CHAT_PROVIDERS,
    LABEL_LANES,
    MAX_PROMPT_BYTES,
    RADIO_LIKE_PREFIXES,
    SAFE_AGENT_RE,
    SUPPORTED_PROVIDERS,
    allow_vercel,
    direct_label_allowed,
    label_lane,
    opencode_max_wait,
    parse_agents,
    provider_timeout,
    queue_max_wait,
    validate_label,
)
from .providers import call_agent
from .telemetry import record, record_legacy


ProviderCaller = Callable[[AgentSpec, DispatchRequest, float, dict[str, str]], ProviderResult]
SAFE_FAILURE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
KNOWN_FAILURE_KINDS = frozenset({
    "adapter_error",
    "backoff",
    "cancelled",
    "disabled",
    "empty_output",
    "failed",
    "gate_giveup",
    "http_error",
    "invalid_output",
    "invalid_provider",
    "invalid_response",
    "image_context_expired",
    "unsupported_image_model",
    "output_too_large",
    "provider_error",
    "provider_failed",
    "queue_giveup",
    "rate_limit",
    "timeout",
    "transport_error",
    "truncated",
    "validator_failed",
})


# Shared wall-clock budget of one chain that contains a Direct HTTP spec (queues and
# explicit fallback attempts included).  Long generation lanes (RADIO / CORNER /
# IMPROVE) get the 240 s generation ceiling (matching RADIO_CODEX_TIMEOUT and
# direct_http.GENERATION_LIMITS.max_timeout_sec); COMMENT and the rest keep the
# original 45 s so live replies never wait longer.
DIRECT_CHAIN_BUDGET_SEC = 45.0
DIRECT_GENERATION_CHAIN_BUDGET_SEC = 240.0
# Ceiling of an explicit per-request budget; keeps the live generation window bounded.
MAX_DIRECT_CHAIN_BUDGET_SEC = 360.0


def _direct_chain_budget(request: DispatchRequest) -> float:
    if request.direct_chain_budget_sec is not None:
        return float(request.direct_chain_budget_sec)
    if request.label.startswith(RADIO_LIKE_PREFIXES):
        return DIRECT_GENERATION_CHAIN_BUDGET_SEC
    return DIRECT_CHAIN_BUDGET_SEC


def _state_dir(g, env: dict[str, str]) -> Path:
    configured = env.get("DOCICH_LLM_STATE_DIR")
    if configured:
        return Path(configured).resolve()
    repo_root = getattr(g, "repo_root", None)
    return ((Path(repo_root) if repo_root else Path.cwd()) / "tmp" / "state" / "llm").resolve()


def _store(state_dir: Path, env: dict[str, str]) -> BackoffStore:
    backoff = Path(env.get("AI_BACKOFF_DIR", state_dir / "backoff"))
    streak = Path(env.get("AI_FAIL_STREAK_DIR", state_dir / "failure_streak"))
    failure = Path(env.get("DOCICH_LLM_FAILURE_BACKOFF_DIR", state_dir / "failure_backoff"))
    return BackoffStore(backoff, streak, failure)


def _queue_path(state_dir: Path, label: str, env: dict[str, str]) -> Path:
    explicit = env.get("AI_GENERATION_QUEUE_LOCK_DIR")
    if explicit:
        return Path(explicit)
    lane = label_lane(label)
    for _, name, switch in LABEL_LANES:
        if name == lane and env.get(switch, "1") != "1":
            return state_dir / "generation_queue" / safe_key(label)
    return state_dir / "generation_queue" / (lane or "other")


def _opencode_path(state_dir: Path, spec: AgentSpec, env: dict[str, str]) -> Path:
    explicit = env.get("OPENCODE_RUN_LOCK_DIR")
    if explicit:
        return Path(explicit)
    scope = f"remote-opencode-{safe_key(spec.raw)}"
    return state_dir / "opencode_locks" / scope


def _write_sidecar(path: Path | None, value: str) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n" if value else "", encoding="utf-8")
    except OSError:
        # Sidecars are diagnostic compatibility outputs, not a reason to abort
        # a successful generation or expose an I/O exception to a worker.
        return


def _safe_failure_kind(value: object, fallback: str) -> str:
    if isinstance(value, str) and value in KNOWN_FAILURE_KINDS and SAFE_FAILURE_RE.fullmatch(value):
        return value
    return fallback


def _validate_output(validator, output: str) -> tuple[bool, str]:
    """Return (accepted, bounded_detail); detail is empty when accepted."""

    evaluate = getattr(validator, "evaluate", None)
    if callable(evaluate):
        try:
            result = evaluate(output)
        except Exception:
            return False, "validator_exception"
        if (not isinstance(result, tuple) or len(result) != 2
                or type(result[0]) is not bool or not isinstance(result[1], str)):
            return False, "validator_exception"
        valid, reason = result
        if valid:
            return True, ""
        return False, reason if reason in VALIDATOR_FAILURE_DETAILS else "validator_rejected"
    try:
        valid = bool(validator(output))
    except Exception:
        return False, "validator_exception"
    return (True, "") if valid else (False, "validator_rejected")


def _positive_float(value: object, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) and parsed > 0 else default


def _nonnegative_int(value: object, default: int) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _remaining_timeout(deadline: float | None, default: float) -> float | None:
    """Clamp one provider attempt to the request-wide deadline."""

    if deadline is None:
        return float(default)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    return min(float(default), remaining)


def _image_context_current(request: DispatchRequest) -> bool:
    try:
        return callable(request.image_guard) and request.image_guard() is True
    except Exception:
        return False


def _request_checks(request: DispatchRequest, env: dict[str, str]) -> None:
    try:
        validate_images(request.images)
    except ValueError as exc:
        raise LlmError("invalid_images") from exc
    if request.images and not callable(request.image_guard):
        raise LlmError("image_guard_required")
    try:
        validate_label(request.label)
    except (LlmError, TypeError) as exc:
        raise LlmError("不正なdispatch labelです") from exc
    if not isinstance(request.prompt, str) or not request.prompt:
        raise LlmError("プロンプトが空です")
    try:
        prompt_bytes = len(request.prompt.encode("utf-8"))
    except UnicodeError as exc:
        raise LlmError("プロンプトの文字コードが不正です") from exc
    if prompt_bytes > MAX_PROMPT_BYTES:
        raise LlmError("プロンプトが大きすぎます")
    if not request.agents:
        raise LlmError("agents は空にできません")
    for spec in request.agents:
        if not isinstance(spec, AgentSpec):
            raise LlmError("agents の要素型が不正です")
        if not isinstance(spec.raw, str) or not SAFE_AGENT_RE.fullmatch(spec.raw):
            raise LlmError("agents に安全でない識別子が含まれています")
        if spec.provider not in SUPPORTED_PROVIDERS:
            raise LlmError("未許可のproviderです")
        try:
            parsed = parse_agents(spec.raw, env)
        except LlmError as exc:
            raise LlmError("agents のprovider/model policyに違反しています") from exc
        if (parsed[0].provider != spec.provider
                or (spec.provider in DIRECT_CHAT_PROVIDERS and parsed[0].model != spec.model)):
            raise LlmError("agents のprovider/modelが一致しません")
    if any(spec.provider in DIRECT_CHAT_PROVIDERS for spec in request.agents):
        # Validate the whole chain too; manually constructed typed requests may
        # otherwise evade parse_agents' no-CLI direct-chat fallback boundary.
        parse_agents(",".join(spec.raw for spec in request.agents), env)
        if not direct_label_allowed(request.label):
            raise LlmError("direct API は通常のCOMMENT/RADIO/CORNER/IMPROVE生成だけに限定されます")
    if request.validator is not None and not callable(request.validator):
        raise LlmError("validator は呼び出し可能である必要があります")
    if request.max_tokens is not None:
        if (type(request.max_tokens) is not int
                or not 1 <= request.max_tokens <= MAX_DIRECT_OUTPUT_TOKENS):
            raise LlmError("max_tokens は Direct generation の上限内の整数である必要があります")
        if not any(spec.provider in DIRECT_CHAT_PROVIDERS for spec in request.agents):
            raise LlmError("max_tokens は Direct API を含まないchainでは指定できません")
    budget = request.direct_chain_budget_sec
    if budget is not None and (
            type(budget) not in (int, float) or not math.isfinite(budget)
            or not 0 < budget <= MAX_DIRECT_CHAIN_BUDGET_SEC
            or not (request.label.startswith(RADIO_LIKE_PREFIXES)
                    or request.label.startswith('COMMENT'))):
        raise LlmError(
            f"direct_chain_budget_sec は RADIO/CORNER/IMPROVE/COMMENT で 0〜{MAX_DIRECT_CHAIN_BUDGET_SEC:.0f} 秒に限ります"
        )


def _improve_job_active(env: dict[str, str]) -> bool:
    state_file = Path(
        env.get("IMPROVE_STATE_FILE")
        or Path(env.get("TMP_STATE_DIR", "tmp/state")) / "improve_state.json"
    )
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(data, dict) or data.get("status") != "running":
        return False
    try:
        pid = int(data.get("pid") or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        started = float(data.get("started_at") or 0)
    except (TypeError, ValueError):
        started = 0
    return not started or time.time() - started <= 7200


def _radio_improve_gate(request: DispatchRequest, env: dict[str, str], deadline: float | None) -> bool:
    """Keep the legacy radio/improvement exclusion without blocking self-improve."""

    if not request.label.startswith("RADIO"):
        return True
    if env.get("AI_GENERATION_QUEUE_ENABLED", "1") != "1":
        return True
    if env.get("AI_RADIO_IMPROVE_GATE", "1") != "1" or not _improve_job_active(env):
        return True
    wait_sec = max(_nonnegative_int(env.get("AI_GENERATION_QUEUE_WAIT_SEC", "2"), 2), 1)
    max_wait = _nonnegative_int(env.get("AI_RADIO_IMPROVE_WAIT_MAX_SEC", "1200"), 1200)
    started = time.monotonic()
    while _improve_job_active(env):
        waited = time.monotonic() - started
        if (max_wait and waited >= max_wait) or (deadline is not None and time.monotonic() >= deadline):
            return False
        sleep_for = float(wait_sec)
        if max_wait:
            sleep_for = min(sleep_for, max(max_wait - waited, 0.05))
        if deadline is not None:
            sleep_for = min(sleep_for, max(deadline - time.monotonic(), 0.05))
        time.sleep(sleep_for)
    return True


class Dispatcher:
    def __init__(
        self,
        *,
        g=None,
        env: dict[str, str] | None = None,
        provider_caller: ProviderCaller | None = None,
    ) -> None:
        self.g = g
        self.env = dict(os.environ if env is None else env)
        self.state_dir = _state_dir(g, self.env)
        self.store = _store(self.state_dir, self.env)
        self.provider_caller = provider_caller or (
            lambda spec, request, timeout, provider_env: call_agent(
                spec, request, timeout=timeout, env=provider_env
            )
        )
        self.telemetry_dir = Path(
            self.env.get("DOCICH_LLM_STATS_DIR", self.state_dir / "stats")
        )
        legacy_stats = self.env.get("DOCICH_LLM_LEGACY_STATS_DIR", "")
        self.legacy_stats_dir = Path(legacy_stats) if legacy_stats else None
        self.legacy_include_all_failed = self.env.get("DOCICH_LLM_LEGACY_ALL_FAILED", "1") != "0"
        self.legacy_include_winner = self.env.get("DOCICH_LLM_LEGACY_WINNER", "1") != "0"

    def _record(self, legacy_agents: tuple[AgentSpec, ...] = (), detail: str = "", **kwargs) -> None:
        record(self.telemetry_dir, detail=detail, **kwargs)
        if self.legacy_stats_dir is not None:
            record_legacy(
                self.legacy_stats_dir,
                agents=legacy_agents,
                include_all_failed=self.legacy_include_all_failed,
                include_winner=self.legacy_include_winner,
                detail=detail,
                **kwargs,
            )

    def dispatch(
        self,
        request: DispatchRequest,
        *,
        overall_timeout_sec: float | None = None,
        last_agent_file: Path | None = None,
        failure_kind_file: Path | None = None,
    ) -> DispatchResult:
        _request_checks(request, self.env)
        _write_sidecar(last_agent_file, "")
        _write_sidecar(failure_kind_file, "")
        agents = request.agents
        if any(spec.provider in DIRECT_CHAT_PROVIDERS for spec in agents):
            agents = peak_priority_agents(agents, self.env)
        deadline = None
        if overall_timeout_sec is not None:
            budget = _positive_float(overall_timeout_sec, 0.0)
            if budget <= 0:
                raise LlmError("overall timeout は正の数である必要があります")
            deadline = time.monotonic() + budget
        if any(spec.provider in DIRECT_CHAT_PROVIDERS for spec in request.agents):
            # One shared budget includes queues and explicit fallback attempts.
            direct_deadline = time.monotonic() + _direct_chain_budget(request)
            deadline = direct_deadline if deadline is None else min(deadline, direct_deadline)
        if not _radio_improve_gate(request, self.env, deadline):
            _write_sidecar(failure_kind_file, "gate_giveup")
            self._record(event="failure", label=request.label, spec=agents[0] if agents else None,
                       returncode=91, failure_kind="gate_giveup")
            return DispatchResult(91, failure_kind="gate_giveup", detail="gate_giveup")

        skipped = 0
        attempted = 0
        saw_rate_limit = False
        saw_timeout = False
        skipped_failure_backoff = 0

        for spec in agents:
            if request.images and not image_capable(spec, self.env):
                skipped += 1
                self._record(event="skipped", label=request.label,
                       spec=spec, failure_kind="unsupported_image_model")
                continue
            if not allow_vercel(spec, self.env):
                skipped += 1
                self._record(event="skipped", label=request.label, spec=spec, failure_kind="disabled")
                continue
            remaining = self.store.remaining(spec)
            if remaining > 0:
                skipped += 1
                saw_rate_limit = True
                self._record(event="skipped", label=request.label, spec=spec, failure_kind="backoff")
                continue
            if self.store.failure_remaining(spec, request.label) > 0:
                skipped += 1
                skipped_failure_backoff += 1
                self._record(event="skipped", label=request.label, spec=spec, failure_kind="backoff")
                continue
            if request.cancelled is not None and request.cancelled():
                # The caller (e.g. a rolled-back game switch) no longer wants
                # this output: stop before spending another, possibly paid,
                # provider stage on a result nobody will read.
                _write_sidecar(failure_kind_file, "cancelled")
                return DispatchResult(130, failure_kind="cancelled", attempted=attempted, skipped=skipped)
            if deadline is not None and time.monotonic() >= deadline:
                _write_sidecar(failure_kind_file, "timeout")
                return DispatchResult(124, failure_kind="timeout", attempted=attempted, skipped=skipped)

            timeout = provider_timeout(request.label, spec, request.timeout_sec, self.env)
            queue_lock = None
            if self.env.get("AI_GENERATION_QUEUE_ENABLED", "1") == "1":
                queue_lock = FileLock(
                    _queue_path(self.state_dir, request.label, self.env),
                    label=request.label,
                    wait_sec=_positive_float(self.env.get("AI_GENERATION_QUEUE_WAIT_SEC", "2"), 2),
                    max_wait_sec=queue_max_wait(request.label, self.env),
                )
            started = time.monotonic()
            deadline_exhausted = False
            provider_lock = None
            try:
                if queue_lock is not None:
                    try:
                        queue_lock.acquire(deadline=deadline)
                    except LockTimeout:
                        if deadline is not None and time.monotonic() >= deadline:
                            result = ProviderResult(124, failure_kind="timeout", detail="timeout")
                            deadline_exhausted = True
                        else:
                            result = ProviderResult(92, failure_kind="queue_giveup", detail="queue_giveup")
                    else:
                        result = None
                else:
                    result = None

                if result is None:
                    if (
                        spec.provider in {"amd", "openrouter", "opencode", "opencode-go", "vercel"}
                        and self.env.get("OPENCODE_RUN_LOCK_ENABLED", "1") == "1"
                    ):
                        provider_lock = FileLock(
                            _opencode_path(self.state_dir, spec, self.env),
                            label=request.label,
                            wait_sec=_positive_float(self.env.get("OPENCODE_RUN_LOCK_WAIT_SEC", "2"), 2),
                            stale_sec=max(_nonnegative_int(self.env.get("OPENCODE_RUN_LOCK_STALE_SEC", "1800"), 1800), 60),
                            max_wait_sec=opencode_max_wait(self.env),
                        )
                        try:
                            provider_lock.acquire(deadline=deadline)
                        except LockTimeout:
                            result = ProviderResult(124, failure_kind="timeout", detail="timeout")
                            deadline_exhausted = deadline is not None and time.monotonic() >= deadline
                    if result is None:
                        provider_timeout_sec = _remaining_timeout(deadline, timeout)
                        if provider_timeout_sec is None:
                            result = ProviderResult(124, failure_kind="timeout", detail="timeout")
                            deadline_exhausted = True
                        elif request.images and not _image_context_current(request):
                            result = ProviderResult(1, failure_kind="image_context_expired")
                        else:
                            attempted += 1
                            self._record(event="attempt", label=request.label, spec=spec)
                            result = self.provider_caller(spec, request, provider_timeout_sec, self.env)
            except Exception:
                # Adapter bugs and unavailable binaries are a normal fallback
                # condition; the exception body must never reach telemetry.
                result = ProviderResult(1, failure_kind="provider_failed", detail="adapter_error")
            finally:
                if provider_lock is not None:
                    provider_lock.release()
                if queue_lock is not None:
                    queue_lock.release()

            if not isinstance(result, ProviderResult):
                result = ProviderResult(1, failure_kind="provider_failed", detail="adapter_error")
            if request.images and result.failure_kind == "image_context_expired":
                _write_sidecar(failure_kind_file, "image_context_expired")
                self._record(event="failure", label=request.label,
                       failure_kind="image_context_expired", returncode=1)
                return DispatchResult(1, failure_kind="image_context_expired",
                                      attempted=attempted, skipped=skipped)
            if (request.images and result.returncode == 0
                    and (type(result.images_sent) is not int
                         or result.images_sent != len(request.images))):
                result = ProviderResult(1, failure_kind="invalid_response",
                                        detail="image_delivery_unverified")
            try:
                returncode = int(result.returncode)
            except (TypeError, ValueError):
                returncode = 1
            output = result.output if isinstance(result.output, str) else ""
            latency_ms = int((time.monotonic() - started) * 1000)
            if deadline_exhausted:
                self._record(
                    event="failure",
                    label=request.label,
                    spec=spec,
                    returncode=124,
                    failure_kind="timeout",
                    latency_ms=latency_ms,
                )
                _write_sidecar(failure_kind_file, "timeout")
                return DispatchResult(124, failure_kind="timeout", attempted=attempted, skipped=skipped)
            if returncode == 92:
                self._record(event="queue_giveup", label=request.label, spec=spec, returncode=92, failure_kind="queue_giveup", latency_ms=latency_ms)
                _write_sidecar(failure_kind_file, "queue_giveup")
                return DispatchResult(92, failure_kind="queue_giveup", attempted=attempted, skipped=skipped)

            valid = returncode == 0 and bool(output)
            validator_failed = False
            validator_detail = ""
            if valid and request.validator is not None:
                valid, validator_detail = _validate_output(request.validator, output)
                validator_failed = not valid
            if valid:
                self.store.clear_failure(spec, request.label)
                _write_sidecar(last_agent_file, spec.raw)
                self._record(event="success", label=request.label, spec=spec, latency_ms=latency_ms)
                return DispatchResult(
                    0,
                    output=output,
                    last_agent=spec.raw,
                    attempted=attempted,
                    skipped=skipped,
                    images_sent=result.images_sent,
                )

            fallback_kind = "invalid_output" if returncode == 0 else "provider_failed"
            failure_kind = "validator_failed" if validator_failed else _safe_failure_kind(result.failure_kind, fallback_kind)
            recorded_returncode = 0 if validator_failed else returncode
            if validator_failed:
                failure_detail = validator_detail or "validator_rejected"
            elif spec.provider in DIRECT_CHAT_PROVIDERS:
                failure_detail = result.detail if isinstance(result.detail, str) else ""
            else:
                failure_detail = ""
            if not validator_failed and (returncode == 124 or failure_kind == "timeout"):
                # An individual provider hit its own timeout before the chain
                # deadline: the chain already burned real model time, so this
                # fact must survive the end-of-chain fold (docich#7714).
                saw_timeout = True
            if not validator_failed and (returncode == 79 or failure_kind == "rate_limit"):
                saw_rate_limit = True
                try:
                    self.store.set(spec, model_backoff_seconds(spec, request.label, self.env))
                except OSError:
                    pass
            elif not validator_failed and returncode != 0:
                try:
                    streak = self.store.record_failure(spec, request.label)
                    self.store.set_failure(
                        spec, request.label, failure_backoff_seconds(self.env, streak)
                    )
                except OSError:
                    pass
            self._record(
                event="failure",
                label=request.label,
                spec=spec,
                returncode=recorded_returncode,
                failure_kind=failure_kind,
                latency_ms=latency_ms,
                detail=failure_detail,
            )

        if attempted == 0 and skipped_failure_backoff > 0 and not saw_rate_limit:
            # A scoped generic-failure backoff skip is a healthy circuit
            # breaker, not a new model-chain outage: mirror the shell policy
            # and do not project a terminal all_failed event for it.
            _write_sidecar(failure_kind_file, "failed")
            return DispatchResult(
                1,
                failure_kind="failed",
                attempted=attempted,
                skipped=skipped,
                detail="failure_backoff",
            )

        if saw_timeout:
            # Preserve timeout across the fold: callers (screen replies) treat
            # 124 as do-not-retry, and folding it into all_agents_failed would
            # invite a second full LLM invocation (docich#7714).
            _write_sidecar(failure_kind_file, "timeout")
            self._record(event="failure", label=request.label, returncode=124, failure_kind="timeout",
                         legacy_agents=agents)
            return DispatchResult(
                124,
                failure_kind="timeout",
                attempted=attempted,
                skipped=skipped,
                detail="all_agents_failed",
            )
        final_kind = "rate_limit" if saw_rate_limit else "failed"
        _write_sidecar(failure_kind_file, final_kind)
        self._record(event="failure", label=request.label, returncode=1, failure_kind=final_kind,
                     legacy_agents=agents)
        return DispatchResult(
            1,
            failure_kind=final_kind,
            attempted=attempted,
            skipped=skipped,
            detail="all_agents_failed",
        )
