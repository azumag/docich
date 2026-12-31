import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import ai_generate  # noqa: E402
import docich.llm.dispatch as dispatch_module  # noqa: E402
from docich.llm.backoff import model_backoff_seconds  # noqa: E402
from docich.llm.contracts import DispatchRequest, DispatchResult, ProviderResult  # noqa: E402
from docich.llm.dispatch import Dispatcher  # noqa: E402
from docich.llm.policy import parse_agents  # noqa: E402


class TestNativeAiGenerate(unittest.TestCase):
    def _prompt(self, root: Path) -> Path:
        prompt = root / "prompt.txt"
        prompt.write_text("generate something\n", encoding="utf-8")
        return prompt

    def test_dry_run_is_game_independent_and_does_not_call_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = self._prompt(Path(tmp))
            with mock.patch("docich.llm.dispatch.call_agent") as call_agent:
                rc, detail = ai_generate.run_ai(
                    None,
                    game_name=None,
                    label="COMMENT:test",
                    agents="opencode:deepseek-v4-flash,opencode:second",
                    prompt_file=prompt,
                    dry_run=True,
                )
            self.assertEqual(rc, 0)
            self.assertIn("backend=native", detail)
            self.assertIn("COMMENT:test", detail)
            self.assertIn("opencode/deepseek-v4-flash", detail)
            call_agent.assert_not_called()

    def test_real_run_remains_explicitly_gated(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = self._prompt(Path(tmp))
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("DOCICH_ALLOW_REAL_AI", None)
                with self.assertRaises(ai_generate.AiError) as ctx:
                    ai_generate.run_ai(
                        None,
                        label="COMMENT",
                        agents="opencode:fixture",
                        prompt_file=prompt,
                    )
            self.assertIn("DOCICH_ALLOW_REAL_AI", str(ctx.exception))

    def test_run_prompt_remains_explicitly_gated(self):
        with mock.patch("docich.llm.dispatch.call_agent") as call_agent:
            with self.assertRaises(ai_generate.AiError) as ctx:
                ai_generate.run_prompt(
                    None,
                    label="COMMENT:test",
                    agents="opencode:fixture",
                    prompt_text="private prompt",
                    env={},
                )
        self.assertIn("DOCICH_ALLOW_REAL_AI", str(ctx.exception))
        call_agent.assert_not_called()

    def test_input_policy_rejects_unsafe_or_retired_agents(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = self._prompt(Path(tmp))
            for label, agents in (
                ("NEWS", "codex"),
                ("COMMENT", "opencode:x;true"),
                ("COMMENT", "minimax"),
                ("COMMENT", "opencode:x,,opencode:y"),
            ):
                with self.subTest(label=label, agents=agents), self.assertRaises(ai_generate.AiError):
                    ai_generate.run_ai(
                        None,
                        label=label,
                        agents=agents,
                        prompt_file=prompt,
                        dry_run=True,
                    )

    def test_dispatch_falls_back_and_writes_only_sanitized_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_STATS_DIR": str(root / "stats"),
                "DOCICH_LLM_TELEMETRY": "1",
            }
            calls = []

            def provider(spec, request, timeout, provider_env):
                calls.append((spec.raw, request.label, timeout))
                if spec.raw == "opencode:first":
                    return ProviderResult(1, failure_kind="provider_failed")
                return ProviderResult(0, output="answer")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="private prompt must not be persisted",
                agents=parse_agents("opencode:first,opencode:second", env),
            )
            last_agent = root / "last_agent"
            failure_kind = root / "failure_kind"
            result = Dispatcher(env=env, provider_caller=provider).dispatch(
                request,
                last_agent_file=last_agent,
                failure_kind_file=failure_kind,
            )

            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.output, "answer")
            self.assertEqual(result.last_agent, "opencode:second")
            self.assertEqual([item[0] for item in calls], ["opencode:first", "opencode:second"])
            self.assertEqual(last_agent.read_text(encoding="utf-8").strip(), "opencode:second")
            self.assertEqual(failure_kind.read_text(encoding="utf-8"), "")
            telemetry = (root / "stats").glob("*.jsonl")
            rows = "\n".join(path.read_text(encoding="utf-8") for path in telemetry)
            self.assertNotIn("private prompt", rows)
            self.assertNotIn("answer", rows)

    def test_individual_provider_timeout_survives_the_all_failed_fold(self):
        # docich#7714: a provider that hits its own timeout before the chain
        # deadline must surface as returncode 124 at end-of-chain. Folding it
        # into all_agents_failed (rc=1) makes screen replies retry as text-only
        # and pay for a second full LLM invocation.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_STATS_DIR": str(root / "stats"),
            }

            def provider(spec, request, timeout, provider_env):
                if spec.raw == "opencode:first":
                    return ProviderResult(124, failure_kind="timeout", detail="timeout")
                return ProviderResult(1, failure_kind="provider_failed")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="p",
                agents=parse_agents("opencode:first,opencode:second", env),
            )
            result = Dispatcher(env=env, provider_caller=provider).dispatch(request)

            self.assertEqual(result.returncode, 124)
            self.assertEqual(result.failure_kind, "timeout")
            self.assertEqual(result.detail, "all_agents_failed")

    def test_cancelled_chain_aborts_before_any_provider_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_STATS_DIR": str(root / "stats"),
            }
            calls = []

            def provider(spec, request, timeout, provider_env):
                calls.append(spec.raw)
                return ProviderResult(0, output="answer")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="p",
                agents=parse_agents("opencode:first,opencode:second", env),
                cancelled=lambda: True,
            )
            result = Dispatcher(env=env, provider_caller=provider).dispatch(request)

            self.assertEqual(result.returncode, 130)
            self.assertEqual(result.failure_kind, "cancelled")
            self.assertEqual(calls, [])

    def test_cancel_mid_chain_skips_the_remaining_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_STATS_DIR": str(root / "stats"),
            }
            calls = []
            cancelled_now = []

            def provider(spec, request, timeout, provider_env):
                calls.append(spec.raw)
                # The coordinator cancels the switch while the first stage is
                # in flight; the following (paid) stage must never start.
                cancelled_now.append(True)
                return ProviderResult(1, failure_kind="provider_failed")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="p",
                agents=parse_agents("opencode:first,opencode:second", env),
                cancelled=lambda: bool(cancelled_now),
            )
            result = Dispatcher(env=env, provider_caller=provider).dispatch(request)

            self.assertEqual(result.returncode, 130)
            self.assertEqual(result.failure_kind, "cancelled")
            self.assertEqual(calls, ["opencode:first"])

    def test_uncancelled_chain_is_unaffected_by_the_new_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_STATS_DIR": str(root / "stats"),
            }

            def provider(spec, request, timeout, provider_env):
                return ProviderResult(0, output="answer")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="p",
                agents=parse_agents("opencode:first", env),
                cancelled=lambda: False,
            )
            result = Dispatcher(env=env, provider_caller=provider).dispatch(request)

            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.output, "answer")

    def test_rate_limit_backoff_skips_the_same_agent_on_the_next_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_TELEMETRY": "0",
                "AI_BACKOFF_SEC_ITEMS": "first:30",
            }
            request = DispatchRequest(
                label="COMMENT:test",
                prompt="prompt",
                agents=parse_agents("opencode:first,opencode:second", env),
            )
            first_calls = []

            def first_provider(spec, request, timeout, provider_env):
                first_calls.append(spec.raw)
                if spec.raw == "opencode:first":
                    return ProviderResult(79, failure_kind="rate_limit")
                return ProviderResult(0, output="fallback")

            first = Dispatcher(env=env, provider_caller=first_provider).dispatch(request)
            self.assertEqual(first.returncode, 0)
            self.assertEqual(first.last_agent, "opencode:second")
            self.assertEqual(first_calls, ["opencode:first", "opencode:second"])

            second_calls = []

            def second_provider(spec, request, timeout, provider_env):
                second_calls.append(spec.raw)
                return ProviderResult(0, output="second")

            second = Dispatcher(env=env, provider_caller=second_provider).dispatch(request)
            self.assertEqual(second.returncode, 0)
            self.assertEqual(second.last_agent, "opencode:second")
            self.assertEqual(second_calls, ["opencode:second"])

    def test_muse_free_backoff_uses_model_suffix_and_utc_reset(self):
        env = {
            "AI_BACKOFF_SEC_ITEMS": (
                "muse-spark-1.3-contributor-free:86400 "
                "muse-spark-1.3-contributor:86400"
            )
        }
        free = parse_agents("opencode:muse-spark-1.3-contributor-free", env)[0]
        paid = parse_agents("opencode-go:muse-spark-1.3-contributor", env)[0]
        self.assertEqual(model_backoff_seconds(free, "RADIO", env, now=1788807600), 18000)
        self.assertEqual(model_backoff_seconds(paid, "RADIO", env, now=1788807600), 86400)

        shorter = dict(env)
        shorter["AI_BACKOFF_SEC_ITEMS"] = "muse-spark-1.3-contributor-free:300"
        self.assertEqual(model_backoff_seconds(free, "RADIO", shorter, now=1788807600), 300)

    def test_validator_rejection_falls_back_without_model_backoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_TELEMETRY": "0",
            }
            calls = []

            def provider(spec, request, timeout, provider_env):
                calls.append(spec.raw)
                return ProviderResult(0, output="bad" if spec.raw == "opencode:first" else "good")

            request = DispatchRequest(
                label="RADIO:test",
                prompt="prompt",
                agents=parse_agents("opencode:first,opencode:second", env),
                validator=lambda output: output == "good",
            )
            result = Dispatcher(env=env, provider_caller=provider).dispatch(request)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.output, "good")
            self.assertEqual(calls, ["opencode:first", "opencode:second"])
            self.assertFalse((root / "backoff" / "opencode:first").exists())

    def test_dispatch_reclamps_provider_timeout_after_lock_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_TELEMETRY": "0",
                "AI_GENERATION_QUEUE_ENABLED": "1",
                "OPENCODE_RUN_LOCK_ENABLED": "1",
            }
            clock = [100.0]
            observed_timeouts = []

            class DelayingLock:
                def __init__(self, *args, **kwargs):
                    pass

                def acquire(self, *, deadline=None):
                    clock[0] += 0.3

                def release(self):
                    pass

            def provider(spec, request, timeout, provider_env):
                observed_timeouts.append(timeout)
                return ProviderResult(0, output="ok")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="prompt",
                agents=parse_agents("opencode:foo", env),
                timeout_sec=10,
            )
            with (
                mock.patch.object(dispatch_module, "FileLock", DelayingLock),
                mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]),
            ):
                result = Dispatcher(env=env, provider_caller=provider).dispatch(
                    request,
                    overall_timeout_sec=1,
                )

            self.assertEqual(result.returncode, 0)
            self.assertEqual(len(observed_timeouts), 1)
            self.assertAlmostEqual(observed_timeouts[0], 0.4, places=6)

    def test_dispatch_does_not_start_provider_after_lock_wait_exhausts_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "DOCICH_LLM_STATE_DIR": str(root / "state"),
                "AI_BACKOFF_DIR": str(root / "backoff"),
                "AI_FAIL_STREAK_DIR": str(root / "streak"),
                "DOCICH_LLM_TELEMETRY": "0",
                "AI_GENERATION_QUEUE_ENABLED": "1",
                "OPENCODE_RUN_LOCK_ENABLED": "1",
            }
            clock = [100.0]
            calls = []

            class DelayingLock:
                def __init__(self, *args, **kwargs):
                    pass

                def acquire(self, *, deadline=None):
                    clock[0] += 0.6

                def release(self):
                    pass

            def provider(spec, request, timeout, provider_env):
                calls.append(timeout)
                return ProviderResult(0, output="must not run")

            request = DispatchRequest(
                label="COMMENT:test",
                prompt="prompt",
                agents=parse_agents("opencode:foo", env),
                timeout_sec=10,
            )
            with (
                mock.patch.object(dispatch_module, "FileLock", DelayingLock),
                mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]),
            ):
                result = Dispatcher(env=env, provider_caller=provider).dispatch(
                    request,
                    overall_timeout_sec=1,
                )

            self.assertEqual(result.returncode, 124)
            self.assertEqual(result.failure_kind, "timeout")
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()


def test_radio_direct_api_is_accepted_by_dispatch_guard(tmp_path):
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(
        label="RADIO:paper-script",
        prompt="synthetic",
        agents=parse_agents("cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8", env),
    )
    calls = []
    def provider(spec, request, timeout, provider_env):
        calls.append((spec.raw, request.label, timeout))
        return ProviderResult(0, output="radio direct")
    result = Dispatcher(env=env, provider_caller=provider).dispatch(request)
    assert result.returncode == 0 and result.output == "radio direct"
    assert len(calls) == 1
    assert calls[0][:2] == ("cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8", "RADIO:paper-script")
    # RADIO is a long generation lane: the Direct chain budget is the generation ceiling.
    assert 0 < calls[0][2] <= 240.0


def test_direct_chat_chain_shares_45_second_budget(tmp_path):
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label="COMMENT:direct", prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano,vercel-api:openai/gpt-4.1-nano", env))
    clock = [100.]
    budgets = []
    def provider(spec, request, timeout, provider_env):
        budgets.append(timeout)
        if spec.provider == "openrouter-api":
            clock[0] += 30.
            return ProviderResult(1, failure_kind="provider_failed")
        return ProviderResult(0, output="second direct")
    with mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]):
        result = Dispatcher(env=env, provider_caller=provider).dispatch(request)
    assert result.returncode == 0 and budgets == [45., 15.]


@pytest.mark.parametrize("label,budget", [
    ("CORNER:jiji-news-briefing", 240.), ("RADIO:paper-script", 240.), ("IMPROVE:x", 240.),
    ("COMMENT:direct", 45.),
])
def test_direct_chain_budget_follows_the_lane(tmp_path, label, budget):
    from docich.llm import direct_http
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label=label, prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano,vercel-api:openai/gpt-4.1-nano", env),
        timeout_sec=300)
    clock = [100.]
    budgets = []
    def provider(spec, request, timeout, provider_env):
        budgets.append(timeout)
        if spec.provider == "openrouter-api":
            clock[0] += 30.
            return ProviderResult(1, failure_kind="provider_failed")
        return ProviderResult(0, output="second direct")
    with mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]):
        result = Dispatcher(env=env, provider_caller=provider).dispatch(request)
    assert result.returncode == 0 and budgets == [budget, budget - 30.]
    assert dispatch_module.DIRECT_GENERATION_CHAIN_BUDGET_SEC == direct_http.GENERATION_LIMITS.max_timeout_sec
    assert dispatch_module.DIRECT_CHAIN_BUDGET_SEC == direct_http.CHAT_LIMITS.max_timeout_sec


def test_comment_explicit_chain_budget_is_honored(tmp_path):
    # docich#7600: 画面付き COMMENT は frame 有効窓（最大60s）の明示 budget を
    # 持てる。45s の既定 clamp に潰されないこと。
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label="COMMENT:x", prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano", env),
        timeout_sec=300, direct_chain_budget_sec=58.)
    clock = [100.]
    budgets = []
    def provider(spec, request, timeout, provider_env):
        budgets.append(timeout)
        return ProviderResult(0, output="ok")
    with mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]):
        result = Dispatcher(env=env, provider_caller=provider).dispatch(request)
    assert result.returncode == 0 and budgets == [58.]


def test_direct_generation_chain_budget_still_yields_to_a_shorter_caller_deadline(tmp_path):
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label="CORNER:x", prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano", env), timeout_sec=300)
    clock = [100.]
    budgets = []
    def provider(spec, request, timeout, provider_env):
        budgets.append(timeout)
        return ProviderResult(0, output="ok")
    with mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]):
        result = Dispatcher(env=env, provider_caller=provider).dispatch(request, overall_timeout_sec=55.)
    assert result.returncode == 0 and budgets == [55.]


def test_explicit_direct_chain_budget_lets_a_validator_failure_fall_back(tmp_path):
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label="CORNER:jiji-news-briefing", prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano,vercel-api:openai/gpt-4.1-nano", env),
        timeout_sec=120, validator=lambda text: text == "good", direct_chain_budget_sec=300.)
    clock = [100.]
    budgets = []
    def provider(spec, request, timeout, provider_env):
        budgets.append(timeout)
        clock[0] += 100.
        return ProviderResult(0, output="bad" if spec.provider == "openrouter-api" else "good")
    with mock.patch.object(dispatch_module.time, "monotonic", side_effect=lambda: clock[0]):
        result = Dispatcher(env=env, provider_caller=provider).dispatch(request, overall_timeout_sec=300.)
    # Stage 1 used 100 s and failed validation; stage 2 still gets a full 120 s stage.
    assert (result.returncode, result.output) == (0, "good")
    assert budgets == [120., 120.]


@pytest.mark.parametrize("label,budget", [
    ("SYSTEM:x", 100.), ("CORNER:x", 0), ("CORNER:x", 361.), ("CORNER:x", float("nan")),
    ("CORNER:x", True), ("CORNER:x", "300"),
])
def test_direct_chain_budget_is_bounded_and_generation_only(tmp_path, label, budget):
    from docich.llm.contracts import LlmError
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0",
           "DOCICH_LLM_TELEMETRY": "0"}
    request = DispatchRequest(label=label, prompt="synthetic",
        agents=parse_agents("openrouter-api:openai/gpt-4.1-nano", env), direct_chain_budget_sec=budget)
    provider = mock.Mock()
    with pytest.raises(LlmError):
        Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()


def test_dispatch_request_output_token_cap_requires_a_direct_provider(tmp_path):
    from docich.llm.contracts import LlmError
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    request = DispatchRequest(label="CORNER:x", prompt="synthetic",
        agents=parse_agents("opencode:fixture", env), max_tokens=256)
    provider = mock.Mock()
    with pytest.raises(LlmError):
        Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()


def test_generic_failure_backoff_is_scoped_by_label_lane(tmp_path):
    env = {
        "DOCICH_LLM_STATE_DIR": str(tmp_path / "state"),
        "AI_BACKOFF_DIR": str(tmp_path / "backoff"),
        "AI_FAIL_STREAK_DIR": str(tmp_path / "streak"),
        "DOCICH_LLM_TELEMETRY": "0",
        "AI_GENERATION_QUEUE_ENABLED": "0",
        "OPENCODE_RUN_LOCK_ENABLED": "0",
    }
    spec = parse_agents("opencode:first", env)[0]

    def failing(*_args):
        return ProviderResult(1, failure_kind="provider_failed", detail="direct_timeout")

    first = Dispatcher(env=env, provider_caller=failing).dispatch(
        DispatchRequest("RADIO:theme", "prompt", (spec,)))
    assert first.returncode == 1

    dispatcher = Dispatcher(env=env, provider_caller=failing)
    assert dispatcher.store.remaining(spec) == 0
    assert dispatcher.store.failure_remaining(spec, "RADIO:news") > 0
    assert dispatcher.store.failure_remaining(spec, "COMMENT:x") == 0
    assert dispatcher.store.failure_remaining(spec, "RADIO:theme:prepass") == 0

    calls = []

    def ok(spec, request, timeout, provider_env):
        calls.append(request.label)
        return ProviderResult(0, output="ok")

    comment = Dispatcher(env=env, provider_caller=ok).dispatch(
        DispatchRequest("COMMENT:x", "prompt", (spec,)))
    assert (comment.returncode, comment.output, calls) == (0, "ok", ["COMMENT:x"])

    # RADIO main is still inside its own scoped backoff, while prepass is not.
    radio = Dispatcher(env=env, provider_caller=ok).dispatch(
        DispatchRequest("RADIO:news", "prompt", (spec,)))
    assert (radio.returncode, radio.attempted, radio.skipped, radio.detail) == (
        1, 0, 1, "failure_backoff")
    assert calls == ["COMMENT:x"]
    prepass = Dispatcher(env=env, provider_caller=ok).dispatch(
        DispatchRequest("RADIO:news:prepass", "prompt", (spec,)))
    assert (prepass.returncode, prepass.output) == (0, "ok")
    assert calls == ["COMMENT:x", "RADIO:news:prepass"]


def test_rate_limit_backoff_remains_global_across_lanes(tmp_path):
    env = {
        "DOCICH_LLM_STATE_DIR": str(tmp_path / "state"),
        "AI_BACKOFF_DIR": str(tmp_path / "backoff"),
        "AI_FAIL_STREAK_DIR": str(tmp_path / "streak"),
        "DOCICH_LLM_TELEMETRY": "0",
        "AI_GENERATION_QUEUE_ENABLED": "0",
        "OPENCODE_RUN_LOCK_ENABLED": "0",
    }
    spec = parse_agents("opencode:first", env)[0]
    first = Dispatcher(
        env=env,
        provider_caller=lambda *a: ProviderResult(79, failure_kind="rate_limit"),
    ).dispatch(DispatchRequest("COMMENT:x", "prompt", (spec,)))
    assert (first.returncode, first.failure_kind) == (1, "rate_limit")

    calls = []
    radio = Dispatcher(
        env=env,
        provider_caller=lambda *a: calls.append(1) or ProviderResult(0, output="ok"),
    ).dispatch(DispatchRequest("RADIO:theme", "prompt", (spec,)))
    assert (radio.returncode, radio.failure_kind, radio.attempted, radio.skipped) == (
        1, "rate_limit", 0, 1)
    assert calls == []


def test_model_backoff_matches_direct_http_amd_model_case_insensitively():
    env = {"AI_BACKOFF_SEC_ITEMS": "deepseek-v4.1-flash:123"}
    spec = parse_agents("amd-api:DeepSeek-V4.1-Flash")[0]
    assert model_backoff_seconds(spec, "RADIO:theme", env) == 123


def test_run_prompt_forwards_validator_and_chain_budget():
    seen = {}

    class FakeDispatcher:
        def __init__(self, **kwargs):
            pass

        def dispatch(self, request, **kwargs):
            seen["request"], seen["kwargs"] = request, kwargs
            return DispatchResult(0, output="ok")

    def check(text):
        return True

    with mock.patch.object(ai_generate, "Dispatcher", FakeDispatcher):
        result = ai_generate.run_prompt(None, label="CORNER:x", agents="amd-api:DeepSeek-V4.1-Flash",
                                        prompt_text="synthetic", timeout=120, timeout_sec=300.,
                                        env={"DOCICH_ALLOW_REAL_AI": "1"}, validator=check,
                                        direct_chain_budget_sec=300., max_tokens=123)
    assert result.output == "ok"
    assert seen["request"].validator is check
    assert seen["request"].direct_chain_budget_sec == 300.
    assert seen["request"].max_tokens == 123
    assert seen["kwargs"]["overall_timeout_sec"] == 300.
    with mock.patch.object(ai_generate, "Dispatcher", FakeDispatcher):
        ai_generate.run_prompt(None, label="CORNER:x", agents="amd-api:DeepSeek-V4.1-Flash",
                               prompt_text="synthetic", env={"DOCICH_ALLOW_REAL_AI": "1"})
    assert (seen["request"].validator is None and seen["request"].direct_chain_budget_sec is None
            and seen["request"].max_tokens is None)


@pytest.mark.parametrize("value", [0, -1, 8193, 1.5, True, "256"])
def test_dispatch_request_output_token_cap_is_bounded(tmp_path, value):
    from docich.llm.contracts import LlmError
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    request = DispatchRequest(label="CORNER:x", prompt="synthetic",
        agents=parse_agents("amd-api:DeepSeek-V4.1-Flash", env), max_tokens=value)
    provider = mock.Mock()
    with pytest.raises(LlmError):
        Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()


def test_typed_direct_chat_request_cannot_add_cli_fallback(tmp_path):
    from docich.llm.contracts import AgentSpec, LlmError
    import pytest
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    request = DispatchRequest(label="COMMENT:direct", prompt="synthetic", agents=(
        AgentSpec("openrouter-api:openai/gpt-4.1-nano", "openrouter-api", "openai/gpt-4.1-nano"),
        AgentSpec("opencode:fixture", "opencode", "fixture")))
    provider = mock.Mock()
    with pytest.raises(LlmError): Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()


def test_typed_direct_chat_request_cannot_add_unbounded_local(tmp_path):
    from docich.llm.contracts import AgentSpec, LlmError
    import pytest
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    request = DispatchRequest(label="COMMENT:direct", prompt="synthetic", agents=(
        AgentSpec("openrouter-api:openai/gpt-4.1-nano", "openrouter-api", "openai/gpt-4.1-nano"),
        AgentSpec("local:fixture", "local", "fixture")))
    provider = mock.Mock()
    with pytest.raises(LlmError): Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()


def test_queue_sleep_clamps_to_remaining_deadline_and_max_wait(tmp_path):
    import docich.llm.locks as locks_module
    import pytest
    for deadline, max_wait, expected in ((.05, 0, .05), (None, 1, 1.)):
        path = tmp_path / str(max_wait)
        path.mkdir()
        clock, sleeps = [0.], []
        def sleep(value):
            sleeps.append(value); clock[0] += value
        lock = locks_module.FileLock(path, label="COMMENT:direct", wait_sec=60., max_wait_sec=max_wait)
        with mock.patch.object(locks_module.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(locks_module.time, "sleep", side_effect=sleep), \
                mock.patch.object(lock, "_reap_stale"):
            with pytest.raises(locks_module.LockTimeout): lock.acquire(deadline=deadline)
        assert sleeps == [expected] and clock[0] == expected and path.exists()


def test_typed_direct_model_must_match_declared_agent(tmp_path):
    from docich.llm.contracts import AgentSpec, LlmError
    import pytest
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    request = DispatchRequest(label="COMMENT:direct", prompt="synthetic", agents=(
        AgentSpec("openrouter-api:openai/gpt-4.1-nano", "openrouter-api", "openai/gpt-6-luna"),))
    provider = mock.Mock()
    with pytest.raises(LlmError): Dispatcher(env=env, provider_caller=provider).dispatch(request)
    provider.assert_not_called()
