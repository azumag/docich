from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest import mock

import pytest

GATEWAY_PATH = Path(__file__).resolve().parents[1] / "gateway.py"


def _load_gateway():
    spec = importlib.util.spec_from_file_location("docich_vm_gateway", GATEWAY_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gateway = _load_gateway()


@pytest.mark.parametrize(
    "path",
    [
        "strategy.py",
        "./strategy.py",
        "strategy_helpers/board.py",
        "analyze_board.py",
        "strategy_runner.py",
        "extract_decide_hash.py",
        "tools/policy_bundle.py",
        "strategy/ab_gate.sh",
        "strategy/ab_interleave.sh",
        "core/strategy_runtime.sh",
        "core/config.sh",
        "core/runtime_toggles.sh",
        "set_toggle.sh",
        "game.txt",
    ],
)
def test_protected_paths_match(path: str) -> None:
    assert gateway._is_ab_protected_path(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "kick_chat_daemon.mjs",
        "lib/kick_daemon_state.py",
        "kick_chat.sh",
        "show_status.sh",
        "status_dashboard.py",
        "soren91/strategy.mjs",
        "README.md",
        "tests/test_kick_chat_daemon.mjs",
    ],
)
def test_unrelated_paths_do_not_match(path: str) -> None:
    assert gateway._is_ab_protected_path(path) is False


def _sample_cfg():
    return {
        "repos": {
            "docich": {
                "projections": {
                    "games/soviet_now": "/home/ubuntu/soren",
                }
            }
        }
    }


def test_touches_ab_protected_false_for_unrelated_only(tmp_path: Path) -> None:
    with (
        mock.patch.object(gateway, "submodule_gitlink_at", side_effect=["aaa", "bbb"]),
        mock.patch.object(
            gateway,
            "_changed_paths",
            return_value=["kick_chat_daemon.mjs", "lib/kick_daemon_state.py", "show_status.sh"],
        ),
    ):
        assert (
            gateway._projection_touches_ab_protected_paths(
                _sample_cfg(), "docich", tmp_path, "old", "new", []
            )
            is False
        )


def test_touches_ab_protected_true_for_mixed_range(tmp_path: Path) -> None:
    with (
        mock.patch.object(gateway, "submodule_gitlink_at", side_effect=["aaa", "bbb"]),
        mock.patch.object(
            gateway,
            "_changed_paths",
            return_value=["kick_chat_daemon.mjs", "core/config.sh"],
        ),
    ):
        assert (
            gateway._projection_touches_ab_protected_paths(
                _sample_cfg(), "docich", tmp_path, "old", "new", []
            )
            is True
        )


def test_touches_ab_protected_false_when_gitlink_unchanged(tmp_path: Path) -> None:
    with mock.patch.object(gateway, "submodule_gitlink_at", side_effect=["aaa", "aaa"]):
        assert (
            gateway._projection_touches_ab_protected_paths(
                _sample_cfg(), "docich", tmp_path, "old", "new", []
            )
            is False
        )


def test_touches_ab_protected_fail_closed_on_missing_gitlink_or_error(tmp_path: Path) -> None:
    with mock.patch.object(gateway, "submodule_gitlink_at", side_effect=[None, "bbb"]):
        assert (
            gateway._projection_touches_ab_protected_paths(
                _sample_cfg(), "docich", tmp_path, "old", "new", []
            )
            is True
        )

    with (
        mock.patch.object(gateway, "submodule_gitlink_at", side_effect=["aaa", "bbb"]),
        mock.patch.object(gateway, "_changed_paths", side_effect=RuntimeError("git diff failed")),
    ):
        assert (
            gateway._projection_touches_ab_protected_paths(
                _sample_cfg(), "docich", tmp_path, "old", "new", []
            )
            is True
        )


def test_touches_ab_protected_fail_closed_when_pending_repair_exists(tmp_path: Path) -> None:
    pending = [{"projection": "games/soviet_now", "files": {"kick_chat.sh": {}}}]
    assert (
        gateway._projection_touches_ab_protected_paths(
            _sample_cfg(), "docich", tmp_path, "old", "new", pending
        )
        is True
    )
