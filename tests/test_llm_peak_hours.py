"""Peak-hour ordering for Direct HTTP chains: free, then ember, first during DeepSeek peak."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.llm.contracts import DispatchRequest, ProviderResult  # noqa: E402
from docich.llm.dispatch import Dispatcher  # noqa: E402
from docich.llm.peak_hours import is_peak_hours, peak_priority_agents  # noqa: E402
from docich.llm.policy import parse_agents  # noqa: E402


CHAIN = (
    "amd-api:DeepSeek-V4.1-Flash,"
    "opencode-go-api:beam-contributor,"
    "opencode-go-api:muse-ember-1.1,"
    "cloudflare-api:meta/muse-ember-1.1,"
    "opencode-go-api:deepseek-v4.1-flash"
)
NORMAL = CHAIN.split(",")
PEAK = [
    "opencode-go-api:beam-contributor",
    "opencode-go-api:muse-ember-1.1",
    "cloudflare-api:meta/muse-ember-1.1",
    "amd-api:DeepSeek-V4.1-Flash",
    "opencode-go-api:deepseek-v4.1-flash",
]


def _env(tmp_path, **extra):
    return {
        "DOCICH_LLM_STATE_DIR": str(tmp_path / "state"),
        "AI_BACKOFF_DIR": str(tmp_path / "backoff"),
        "AI_FAIL_STREAK_DIR": str(tmp_path / "streak"),
        "DOCICH_LLM_TELEMETRY": "0",
        "AI_GENERATION_QUEUE_ENABLED": "0",
        "OPENCODE_RUN_LOCK_ENABLED": "0",
        **extra,
    }


def _dispatch_order(tmp_path, chain=CHAIN, **extra):
    env = _env(tmp_path, **extra)
    specs = parse_agents(chain, env)
    calls = []

    def provider(spec, request, timeout, provider_env):
        calls.append(spec.raw)
        return ProviderResult(1, failure_kind="provider_failed")

    result = Dispatcher(env=env, provider_caller=provider).dispatch(
        DispatchRequest("RADIO:theme", "prompt", specs))
    assert result.returncode == 1
    return calls


def test_peak_windows_parse_and_respect_swap_switch():
    base = {"PEAK_HOURS_WINDOWS": "10-13,15-19", "PEAK_HOURS_TZ": "Asia/Tokyo"}
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1000"}) is True
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1259"}) is True
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1300"}) is False
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1500"}) is True
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1900"}) is False
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "09:59"}) is False
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "15:30"}) is True
    assert is_peak_hours({**base, "PEAK_HOURS_TEST_NOW": "1200",
                          "PEAK_HOURS_AGENT_SWAP_ENABLED": "0"}) is False
    assert is_peak_hours({**base, "PEAK_HOURS_WINDOWS": "", "PEAK_HOURS_TEST_NOW": "1200"}) is False
    overnight = {**base, "PEAK_HOURS_WINDOWS": "22-02"}
    assert is_peak_hours({**overnight, "PEAK_HOURS_TEST_NOW": "2300"}) is True
    assert is_peak_hours({**overnight, "PEAK_HOURS_TEST_NOW": "0100"}) is True
    assert is_peak_hours({**overnight, "PEAK_HOURS_TEST_NOW": "0200"}) is False


def test_peak_priority_moves_free_then_ember_first_without_dropping_candidates():
    env = _env(Path("/tmp"))
    specs = parse_agents(CHAIN, env)
    assert [s.raw for s in peak_priority_agents(specs, {**env, "PEAK_HOURS_TEST_NOW": "1200"})] == PEAK
    assert [s.raw for s in peak_priority_agents(specs, {**env, "PEAK_HOURS_TEST_NOW": "1400"})] == NORMAL


@pytest.mark.parametrize("extra,expected", [
    ({"PEAK_HOURS_TEST_NOW": "1200"}, PEAK),
    ({"PEAK_HOURS_TEST_NOW": "1400"}, NORMAL),
    ({"PEAK_HOURS_TEST_NOW": "1200", "PEAK_HOURS_AGENT_SWAP_ENABLED": "0"}, NORMAL),
])
def test_dispatcher_reorders_direct_chain_during_peak(tmp_path, extra, expected):
    assert _dispatch_order(tmp_path, **extra) == expected


def test_peak_priority_keeps_chains_without_the_free_model_unchanged_in_rule():
    env = {**_env(Path("/tmp")), "PEAK_HOURS_TEST_NOW": "1200"}
    without = [raw for raw in NORMAL if "beam" not in raw]
    assert [s.raw for s in peak_priority_agents(parse_agents(",".join(without), env), env)] == [
        raw for raw in PEAK if "beam" not in raw]
    amd_only = parse_agents("amd-api:DeepSeek-V4.1-Flash", env)
    assert peak_priority_agents(amd_only, env) == amd_only


def test_dispatcher_does_not_reorder_non_direct_cli_chain(tmp_path):
    chain = "opencode-go:muse-ember-1.1,opencode:other"
    calls = _dispatch_order(tmp_path, chain=chain, PEAK_HOURS_TEST_NOW="1200")
    assert calls == chain.split(",")
