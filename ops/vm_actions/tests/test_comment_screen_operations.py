"""Owner-only probe/configure/disable operations for comment screen context."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
AUTH = ROOT / "ops" / "vm_actions" / "authorize.py"
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"


def run_auth(**overrides):
    env = {
        "GITHUB_REPOSITORY": "azumag/docich",
        "GITHUB_REPOSITORY_ID": "1327276249",
        "GITHUB_REPOSITORY_OWNER": "azumag",
        "GITHUB_REPOSITORY_OWNER_ID": "9018513",
        "GITHUB_REPOSITORY_PRIVATE": "false",
        "GITHUB_ACTOR": "azumag",
        "GITHUB_ACTOR_ID": "9018513",
        "GITHUB_TRIGGERING_ACTOR": "azumag",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_WORKFLOW_REF": "azumag/docich/.github/workflows/vm-operations.yml@refs/heads/main",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_SHA": "a" * 40,
        "INPUT_OPERATION": "probe_image_model",
        "INPUT_TARGET": "production",
        "INPUT_REF": "main",
        "INPUT_CONFIRM": "production",
        "INPUT_IMAGE_AGENT": "opencode-go-api:muse-ember-1.1",
    }
    env.update(overrides)
    return subprocess.run(["python3", str(AUTH)], text=True, capture_output=True, env=env)


def test_probe_configure_and_disable_are_owner_production_main_confirm_gated():
    for op in ("probe_image_model", "configure_comment_screen", "disable_comment_screen"):
        ok = run_auth(INPUT_OPERATION=op)
        assert ok.returncode == 0, (op, ok.stderr)
        assert json.loads(ok.stdout)["operation"] == op
        assert run_auth(INPUT_OPERATION=op, INPUT_CONFIRM="").returncode != 0
        assert run_auth(INPUT_OPERATION=op, INPUT_TARGET="preview").returncode != 0
        assert run_auth(INPUT_OPERATION=op, INPUT_REF="feature").returncode != 0
        assert run_auth(INPUT_OPERATION=op, GITHUB_ACTOR="collab").returncode != 0


def test_configure_rejects_unreviewed_image_agent():
    for agent in ("", "local:vision", "opencode-go-api:unknown", "opencode-go-api:muse-ember-1.1,amd-api:DeepSeek-V4.1-Flash"):
        result = run_auth(INPUT_OPERATION="configure_comment_screen", INPUT_IMAGE_AGENT=agent)
        assert result.returncode != 0
        assert "invalid image agent" in result.stderr
    ok = run_auth(INPUT_OPERATION="configure_comment_screen",
                  INPUT_IMAGE_AGENT="openrouter-api:openai/gpt-4.1-nano")
    assert ok.returncode == 0, ok.stderr


def test_workflow_wires_fixed_scripts_without_caller_command_input():
    text = WORKFLOW.read_text(encoding="utf-8")
    for needle in (
        "probe_image_model, configure_comment_screen, disable_comment_screen]",
        "image_agent:",
        "opencode-go-api:muse-ember-1.1, openrouter-api:openai/gpt-4.1-nano]",
        "INPUT_IMAGE_AGENT: ${{ inputs.image_agent }}",
        "Probe image-capable comment model",
        "Configure conditional comment screen context",
        "Disable conditional comment screen context",
        "control/ops/vm_actions/probe_image_model.sh",
        "control/ops/vm_actions/configure_comment_screen.sh",
    ):
        assert needle in text, needle
    for operation in ("probe_image_model", "configure_comment_screen", "disable_comment_screen"):
        step = text.split(f"operation == '{operation}'", 1)[1].split("- name:", 1)[0]
        assert "exec docich production $SHA" in step
        assert "inputs.command" not in step
        assert "eval " not in step
