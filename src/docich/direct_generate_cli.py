"""CLI bridge from legacy shell callers to the native Direct HTTP chain.

The bridge deliberately exposes only generation text on stdout.  Diagnostics,
safe failure kinds and validation failures stay on stderr or in the existing
sidecar files so shell callers can use command substitution without scraping
operational logs.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping

from .ai_generate import AiError, run_prompt
from .config import ConfigError, load_global
from .llm.policy import resolve_toml_chain

DEFAULT_CONFIG = "config/docich.soren-live.toml"
DEFAULT_AGENTS = "@direct_default"
DEFAULT_VALIDATOR_TIMEOUT_SEC = 30.0


class DirectGenerateError(RuntimeError):
    """User-facing CLI input or configuration error."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_config_path() -> Path:
    return _repo_root() / DEFAULT_CONFIG


def _read_toml(path: Path) -> Mapping[str, object]:
    try:
        with path.open("rb") as stream:
            doc = tomllib.load(stream)
    except tomllib.TOMLDecodeError as exc:
        raise DirectGenerateError(f"TOML の構文解析に失敗しました: {path}") from exc
    except OSError as exc:
        raise DirectGenerateError(f"設定ファイルを読み込めません: {path}") from exc
    if not isinstance(doc, Mapping):
        raise DirectGenerateError("設定TOMLの形式が不正です")
    return doc


def resolve_agents(raw: str, config_path: Path) -> str:
    """Resolve a literal chain or a fail-closed ``@`` TOML chain reference."""

    value = str(raw or "").strip()
    if not value:
        raise DirectGenerateError("agents は空にできません")
    if not value.startswith("@"):
        return value
    try:
        resolved = resolve_toml_chain(_read_toml(Path(config_path)), value)
    except ValueError as exc:
        raise DirectGenerateError("未知または不正な llm chain preset です") from exc
    if not resolved:
        raise DirectGenerateError("llm chain preset が空です")
    return resolved


def _validator_argv(command: str) -> list[str]:
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        raise DirectGenerateError("validator-cmd を解釈できません") from exc
    if not argv:
        raise DirectGenerateError("validator-cmd は空にできません")
    return argv


_VALIDATOR_EXIT_REASONS = {
    10: "validator_empty_candidate",
    11: "validator_provider_error_text",
    12: "validator_japanese_guard_empty",
    13: "validator_clean_empty",
    14: "validator_invalid_comment_talk",
    15: "validator_semantic_quality_rejected",
    20: "validator_radio_guard_empty",
    21: "validator_radio_provider_error_text",
    22: "validator_radio_parse_failed",
    23: "validator_radio_body_provider_error_text",
    24: "validator_radio_invalid_talk",
    25: "validator_radio_parse_missing_onair_marker",
    26: "validator_radio_parse_missing_summary_marker",
}


class ExternalValidator:
    """Exception-safe external validator returning a bounded failure detail."""

    def __init__(self, argv: list[str], *, timeout_sec: float) -> None:
        self.argv = argv
        self.timeout_sec = float(timeout_sec)

    def evaluate(self, candidate: str) -> tuple[bool, str]:
        try:
            completed = subprocess.run(
                self.argv,
                input=candidate.encode("utf-8"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=self.timeout_sec,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, "validator_timeout"
        except OSError:
            return False, "validator_spawn_error"
        except (UnicodeError, ValueError, subprocess.SubprocessError):
            return False, "validator_error"
        if completed.returncode == 0:
            return True, ""
        return False, _VALIDATOR_EXIT_REASONS.get(completed.returncode, "validator_rejected")

    def __call__(self, candidate: str) -> bool:
        return self.evaluate(candidate)[0]


def make_validator(command: str, *, timeout_sec: float) -> Callable[[str], bool]:
    """Build an exception-safe validator that passes candidate text on stdin.

    Validator output is intentionally discarded: it is operator tooling, not
    part of the generation result, and must never contaminate stdout or leak
    provider text into logs.  A timeout, spawn failure, exception or non-zero
    exit rejects the candidate so the dispatcher can try the next chain stage.
    """

    argv = _validator_argv(command)
    if type(timeout_sec) not in (int, float) or not 0 < float(timeout_sec) <= 120:
        raise DirectGenerateError("validator timeout は 0〜120 秒に限ります")
    return ExternalValidator(argv, timeout_sec=float(timeout_sec))


def _config_tree_root(config_path: Path) -> Path:
    """Match ``docich``'s in-tree/out-of-tree config root rule."""

    root = _repo_root().resolve()
    resolved = Path(config_path).expanduser().resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return resolved.parent
    return root


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docich-direct-generate",
        description="docich native Direct HTTP chain generation bridge",
    )
    parser.add_argument("--label", required=True)
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--agents", default=DEFAULT_AGENTS)
    parser.add_argument("--config", default=str(_default_config_path()))
    parser.add_argument("--timeout", type=int, default=None,
                        help="1段あたりのタイムアウト秒")
    parser.add_argument("--budget", type=float, default=None,
                        help="Direct HTTP chain 全体の予算秒 (RADIO/CORNER/IMPROVE)")
    parser.add_argument("--last-agent-file")
    parser.add_argument("--failure-kind-file")
    parser.add_argument("--validator-cmd",
                        help="候補本文をstdinで受け、exit 0だけを採用する外部検証コマンド")
    parser.add_argument("--validator-timeout", type=float, default=DEFAULT_VALIDATOR_TIMEOUT_SEC,
                        help="validator-cmd 1回あたりのタイムアウト秒")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config_path = Path(args.config).expanduser().resolve()
        agents = resolve_agents(args.agents, config_path)
        validator = None
        if args.validator_cmd:
            validator = make_validator(args.validator_cmd, timeout_sec=args.validator_timeout)
        prompt_path = Path(args.prompt_file).expanduser().resolve()
        try:
            prompt_text = prompt_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise DirectGenerateError("プロンプトファイルを読み込めません") from exc
        g = load_global(_config_tree_root(config_path), config_path)
        result = run_prompt(
            g,
            label=args.label,
            agents=agents,
            prompt_text=prompt_text,
            timeout=args.timeout,
            direct_chain_budget_sec=args.budget,
            last_agent_file=Path(args.last_agent_file) if args.last_agent_file else None,
            failure_kind_file=Path(args.failure_kind_file) if args.failure_kind_file else None,
            env=os.environ,
            validator=validator,
        )
    except (AiError, ConfigError, DirectGenerateError, ValueError) as exc:
        print(f"docich-direct-generate: {exc}", file=sys.stderr)
        return 2
    except Exception:
        # Provider internals and local operator paths must not become stdout/log
        # content for shell callers.  Safe failure kinds are still written to the
        # established sidecar by the dispatcher when dispatch has started.
        print("docich-direct-generate: generation failed", file=sys.stderr)
        return 1

    if result.returncode != 0 or not result.output:
        if result.failure_kind:
            print(f"docich-direct-generate: {result.failure_kind}", file=sys.stderr)
        return result.returncode or 1
    sys.stdout.write(result.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
