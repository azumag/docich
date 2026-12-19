from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/gateway_change_guard.py"
WORKFLOW = ROOT / ".github/workflows/gateway-change-guard.yml"
_spec = importlib.util.spec_from_file_location("gateway_change_guard", SCRIPT)
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def test_target_paths_cover_installer_copy_and_integrity_checked_files():
    install = (ROOT / "ops/vm_actions/install_vm_gateway.sh").read_text(encoding="utf-8")
    for name in guard.TARGETS:
        assert name.startswith("ops/vm_actions/")
        if name == "ops/vm_actions/install_vm_gateway.sh":
            continue
        assert Path(name).name in install
    for evidence_name in (
        "gateway_entry.py", "gateway.py", "ops_brief.py", "projection_io.py",
        "hanjuku_evidence_gateway.py", "hanjuku_evidence.py",
        "tsuitate_status_gateway.py",
    ):
        assert f"ops/vm_actions/{evidence_name}" in guard.TARGETS


def test_no_target_change_passes_without_label():
    code, detail = guard.evaluate(["src/docich/corner_rotation.py"], [])
    assert code == 0
    assert detail == "no installed gateway files changed"


def test_target_change_requires_explicit_label():
    code, detail = guard.evaluate(["ops/vm_actions/gateway.py"], [])
    assert code == 1
    assert detail == ["ops/vm_actions/gateway.py"]
    code, _detail = guard.evaluate(["ops/vm_actions/gateway.py"], [guard.REQUIRED_LABEL])
    assert code == 0


def test_every_installed_gateway_target_requires_the_label():
    for path in sorted(guard.TARGETS):
        code, detail = guard.evaluate([path], [])
        assert code == 1, path
        assert detail == [path]


def test_workflow_contract():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "types: [opened, synchronize, reopened, labeled, unlabeled]" in text
    assert "permissions:\n  contents: read" in text
    assert "actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803" in text
    assert "persist-credentials: false" in text
    assert "gateway_change_guard.py" in text
    assert "ops/vm_actions/gateway.py" not in text


def test_cli_failure_message_names_label_reinstall_contract_and_revert(tmp_path):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"labels": []}}), encoding="utf-8")
    script = """
import sys
sys.path.insert(0, sys.argv[1])
import gateway_change_guard as g
g.changed_files = lambda base, head: ['ops/vm_actions/gateway.py']
raise SystemExit(g.main(['--base', 'a', '--head', 'b', '--event-path', sys.argv[2]]))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(SCRIPT.parent), str(event)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "gateway-install-required" in result.stdout
    assert "install_vm_gateway.sh" in result.stdout
    assert "差分を戻し" in result.stdout
    assert "GATEWAY_CONTRACT_VERSION" in result.stdout
    assert "契約変更を伴う場合のみ" in result.stdout
