from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "scripts" / "systemd" / "docich-free-strategy-worker.service"
ENV_EXAMPLE = ROOT / "scripts" / "systemd" / "free-strategy-worker.env.example"
DOC = ROOT / "docs" / "operations" / "free-strategy-paper-worker.md"


def test_unit_requires_explicit_local_environment_and_enable_flag():
    text = UNIT.read_text(encoding="utf-8")
    assert "EnvironmentFile=/home/ubuntu/.config/docich/free-strategy-worker.env" in text
    assert "EnvironmentFile=-" not in text
    assert "User=ubuntu" in text
    assert "SupplementaryGroups=docker" in text
    assert "free-strategy-worker" in text
    assert "--enabled" in text
    assert "--image ${DOCICH_FREE_STRATEGY_IMAGE}" in text
    assert "--trading-dir ${DOCICH_FREE_STRATEGY_TRADING_DIR}" in text
    assert "--interval ${DOCICH_FREE_STRATEGY_INTERVAL}" in text
    assert "NoNewPrivileges=yes" in text
    assert "CPUQuota=100%" in text
    assert "MemoryMax=1G" in text
    assert "TasksMax=128" in text
    assert "WantedBy=multi-user.target" in text


def test_local_env_example_contains_only_paper_runtime_inputs():
    text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "DOCICH_FREE_STRATEGY_TRADING_DIR=" in text
    assert "DOCICH_FREE_STRATEGY_IMAGE=sha256:" in text
    assert "DOCICH_FREE_STRATEGY_INTERVAL=300" in text
    upper = text.upper()
    for forbidden in ("API_KEY=", "TOKEN=", "SECRET=", "PASSWORD=", "PRIVATE_KEY=", "LIVE="):
        assert forbidden not in upper


def test_operations_doc_requires_vm_check_before_enable_and_excludes_live_orders():
    text = DOC.read_text(encoding="utf-8")
    assert "この確認が終わるまではunitをenableしません" in text
    assert "runsc" in text
    assert "sha256:" in text
    assert "sudo systemctl enable --now docich-free-strategy-worker.service" in text
    assert "実注文" in text
    assert "別設計・別レビュー・別承認" in text


REMOVED_BASENAMES = (
    "docich-free-strategy-improve",
    "docich-free-strategy-dsh",
    "free-strategy-ai.env",
    "free-strategy-dsh.env",
)


def test_timer_units_and_generation_env_examples_are_removed():
    for name in (
        "docich-free-strategy-improve.timer",
        "docich-free-strategy-improve.service",
        "docich-free-strategy-dsh.timer",
        "docich-free-strategy-dsh.service",
        "free-strategy-ai.env.example",
        "free-strategy-dsh.env.example",
    ):
        assert not (ROOT / "scripts" / "systemd" / name).exists(), name


def test_no_repository_reference_to_retired_timer_or_generation_env_remains():
    for base in ("ops", "scripts", "src", "docs", "tests", "bin"):
        base_path = ROOT / base
        if not base_path.exists():
            continue
        for path in base_path.rglob("*"):
            if not path.is_file() or path == Path(__file__):
                continue
            # The operations doc intentionally names the retired units only in the
            # one-time disable/delete commands required for existing VMs.
            if path == DOC:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for name in REMOVED_BASENAMES:
                assert name not in text, (path, name)


def test_operations_doc_uses_external_agent_cli_automation():
    text = DOC.read_text(encoding="utf-8")
    assert "外部エージェントのオートメーション" in text
    assert "bin/docich free-strategy improve --trading-dir" in text
    assert "systemctl disable --now docich-free-strategy-improve.timer" in text
    assert "systemctl disable --now docich-free-strategy-dsh.timer" in text
    assert "free-strategy-ai.env" not in text
    assert "free-strategy-dsh.env" not in text
