#!/usr/bin/env python3
"""CLI と Direct HTTP の出力品質を同じ入力で並べて比べる、本番を汚さない比較ツール。

`[jiji_news_corner] script_agents` を CLI（``amd:DeepSeek-V4.1-Flash``）から
Direct HTTP（``@direct_default``）へ切り替える前の確認用。本番と同じ
``build_llm_prompt()`` と ``docich.ai_generate.run_prompt``（同じ label / timeout）を
使い、エージェントを 1 つずつ単独で呼んで結果を表にする。

本番隔離:
  - ``--execute`` が無ければ実 LLM を呼ばない（プロンプトの大きさと対象だけ表示）。
  - 実行時は一時ディレクトリを作り、LLM の state / backoff / failure streak /
    stats を全部そこへ向け、生成キューを無効にし、終了時に削除する。
  - 速報アーカイブは読むだけ。``covered_ids`` は読みも書きもしない。
  - 本番が足すウェブ調査材料は取得しない（材料なしの ``build_llm_prompt``）。
  - 環境変数・``DispatchResult.detail`` は出力しない（鍵や接続先を出さない）。

Usage:
    python3 scripts/compare_direct_vs_cli.py                 # ドライラン
    python3 scripts/compare_direct_vs_cli.py --execute --show-preview
    python3 scripts/compare_direct_vs_cli.py --execute --json --agents amd-api:DeepSeek-V4.1-Flash
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Callable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from docich import jiji_news_briefing as jiji  # noqa: E402
from docich.ai_generate import run_prompt  # noqa: E402

DEFAULT_CONFIG = REPO_ROOT / "config" / "docich.soren-live.toml"
DEFAULT_AGENTS = (
    "amd:DeepSeek-V4.1-Flash",
    "amd-api:DeepSeek-V4.1-Flash",
    "opencode-go-api:muse-ember-1.1",
    "cloudflare-api:meta/muse-ember-1.1",
    "opencode-go-api:deepseek-v4.1-flash",
)
DEFAULT_MAX_RECORDS = 8
COLUMNS = ("agent", "returncode", "failure_kind", "elapsed_sec", "output_chars",
           "json_ok", "slides_valid", "slides_error", "slide_count", "total_speech_chars")


@dataclass(frozen=True)
class CornerSpec:
    label: str
    timeout: int
    timeout_sec: float
    build_prompt: Callable[[argparse.Namespace], tuple[str, dict]]
    evaluate: Callable[[str], dict]


class CompareError(RuntimeError):
    pass


# ---- jiji_news -----------------------------------------------------------

def _soren_root_from_config(config_path: Path) -> Path:
    import tomllib

    try:
        doc = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CompareError(f"config を読めません: {config_path}") from exc
    webui = doc.get("webui") if isinstance(doc, dict) else None
    raw = webui.get("soren_root") if isinstance(webui, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        raise CompareError("config に [webui] soren_root がありません（--archive-path で指定してください）")
    root = Path(raw.strip()).expanduser()
    return root if root.is_absolute() else REPO_ROOT / root


def _jiji_prompt(args: argparse.Namespace) -> tuple[str, dict]:
    archive = (Path(args.archive_path) if args.archive_path
               else _soren_root_from_config(Path(args.config)) / jiji.ARCHIVE_RELATIVE_PATH)
    window = jiji.resolve_window_seconds(args.window_seconds, os.environ)
    records = jiji.read_breaking_archive(archive, now=time.time(), window_seconds=window)
    # 本番 generate_briefing と同じ並び（新しい順）。covered_ids による除外はしない。
    newest_first = sorted(records, key=lambda item: (float(item.get("ts_epoch") or 0), str(item.get("id") or "")),
                          reverse=True)[:args.max_records]
    if not newest_first:
        raise CompareError(f"窓内（{window} 秒）の速報レコードがありません: {archive}")
    prompt = jiji.build_llm_prompt(newest_first)
    return prompt, {
        "archive_path": str(archive),
        "window_seconds": window,
        "records": len(newest_first),
        "record_ids": [record["id"] for record in newest_first],
        "research_material": "omitted",
    }


def _slide_field_problem(slides: object) -> str:
    """Which slide/field broke ``validate_slides``' field check (names only, never text).

    Mirrors the order of the checks behind its single "invalid slide fields" error.
    """
    if not isinstance(slides, list):
        return ""
    for index, raw in enumerate(slides):
        if not isinstance(raw, dict):
            return f"slide[{index}]: not an object"
        bullets, sources, speech = raw.get("bullets"), raw.get("sources"), raw.get("speech_text")
        checks = (
            ("slide_index", type(raw.get("slide_index")) is int and raw.get("slide_index") == index),
            ("badge", isinstance(raw.get("badge"), str) and bool(raw.get("badge"))),
            ("title", isinstance(raw.get("title"), str) and bool(raw.get("title"))),
            ("topic", isinstance(raw.get("topic"), str)),
            ("bullets count", isinstance(bullets, list) and 3 <= len(bullets) <= jiji.MAX_SLIDE_BULLETS),
            ("bullets item (empty or >90 chars)",
             isinstance(bullets, list) and all(isinstance(i, str) and i and len(i) <= 90 for i in bullets)),
            ("highlight", isinstance(raw.get("highlight"), str) and bool(raw.get("highlight"))),
            ("sources count", isinstance(sources, list) and len(sources) <= jiji.MAX_URLS_PER_SLIDE),
            ("sources item", isinstance(sources, list) and all(jiji._valid_slide_source(i) for i in sources)),
            ("speech_text (empty or >800 chars)", isinstance(speech, str) and bool(speech) and len(speech) <= 800),
        )
        for name, ok in checks:
            if not ok:
                return f"slide[{index}]: {name}"
    return ""


def _jiji_evaluate(output: str) -> dict:
    raw = jiji._extract_json_object(output)
    slides = None
    error = ""
    if raw is not None:
        try:
            slides = jiji.validate_slides(raw.get("slides"))
        except jiji.JijiNewsBriefingError as exc:
            # Fixed, content-free messages ("invalid slide count" etc.).
            error = str(exc)
            if error == "invalid slide fields":
                error = f"{error} ({_slide_field_problem(raw.get('slides')) or 'unknown'})"
        except Exception as exc:
            error = f"error:{type(exc).__name__}"
    shown = slides if slides is not None else (
        [item for item in raw.get("slides") if isinstance(item, dict)]
        if raw is not None and isinstance(raw.get("slides"), list) else [])
    return {
        "json_ok": raw is not None,
        "slides_valid": slides is not None,
        "slides_error": error,
        "slide_count": len(shown),
        "total_speech_chars": sum(len(item.get("speech_text")) for item in shown
                                  if isinstance(item.get("speech_text"), str)),
        "slides": [{"title": str(item.get("title") or ""),
                    "speech": item.get("speech_text") if isinstance(item.get("speech_text"), str) else ""}
                   for item in shown],
    }


CORNERS: dict[str, CornerSpec] = {
    "jiji_news": CornerSpec(label="CORNER:jiji-news-briefing", timeout=jiji.LLM_STAGE_TIMEOUT_S,
                            timeout_sec=jiji.LLM_TOTAL_TIMEOUT_S,
                            build_prompt=_jiji_prompt, evaluate=_jiji_evaluate),
}


# ---- isolation / execution ----------------------------------------------

def isolated_env(base: Mapping[str, str], root: Path) -> dict[str, str]:
    """本番の LLM 状態を一切触らない実行用 env（root 配下へ全部向ける）。"""
    env = dict(base)
    env.update({
        "DOCICH_ALLOW_REAL_AI": "1",
        "DOCICH_LLM_STATE_DIR": str(root / "llm"),
        "AI_BACKOFF_DIR": str(root / "backoff"),
        "AI_FAIL_STREAK_DIR": str(root / "failure_streak"),
        "DOCICH_LLM_STATS_DIR": str(root / "stats"),
        "AI_GENERATION_QUEUE_ENABLED": "0",
    })
    return env


def _agent_failure_kind(stats_dir: Path, label: str, agent: str) -> str:
    """そのエージェント自身の失敗理由（timeout / truncated / provider_failed 等）。

    1 段だけのチェーンでは ``DispatchResult.failure_kind`` は常に全体の ``failed`` に
    なるので、隔離した telemetry（固定メタデータだけ）から段ごとの理由を読む。
    """
    kind = ""
    for path in sorted(stats_dir.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (isinstance(row, dict) and row.get("label") == label and row.get("agent") == agent
                    and row.get("event") in {"failure", "skipped", "queue_giveup"}
                    and isinstance(row.get("failure_kind"), str)):
                kind = row["failure_kind"]
    return kind


def _run_one(spec: CornerSpec, agent: str, prompt: str, env: dict[str, str], *,
             timeout: int, timeout_sec: float) -> dict:
    started = time.monotonic()
    try:
        result = run_prompt(None, label=spec.label, agents=agent, prompt_text=prompt,
                            timeout=timeout, timeout_sec=timeout_sec, env=env)
    except Exception as exc:  # 例外文に設定値が混ざり得るので型名だけ残す
        row = {"agent": agent, "returncode": None, "failure_kind": f"error:{type(exc).__name__}",
               "elapsed_sec": round(time.monotonic() - started, 2), "output_chars": 0}
        row.update(spec.evaluate(""))
        return row
    output = result.output if isinstance(result.output, str) else ""
    failure_kind = "" if result.returncode == 0 else (
        _agent_failure_kind(Path(env["DOCICH_LLM_STATS_DIR"]), spec.label, agent) or result.failure_kind or "")
    row = {"agent": agent, "returncode": result.returncode, "failure_kind": failure_kind,
           "elapsed_sec": round(time.monotonic() - started, 2), "output_chars": len(output)}
    # 本番と同じく、失敗した応答は採用しない（returncode != 0 は空として評価）。
    row.update(spec.evaluate(output if result.returncode == 0 else ""))
    return row


def compare(*, corner: str, agents: Sequence[str], args: argparse.Namespace, execute: bool,
            base_env: Mapping[str, str] | None = None) -> dict:
    spec = CORNERS[corner]
    prompt, meta = spec.build_prompt(args)
    timeout = getattr(args, "timeout", None) or spec.timeout
    timeout_sec = getattr(args, "timeout_sec", None) or max(spec.timeout_sec, timeout + 10.0)
    report = {
        "corner": corner,
        "dry_run": not execute,
        "label": spec.label,
        "timeout": timeout,
        "timeout_sec": timeout_sec,
        "prompt": {"chars": len(prompt), "bytes": len(prompt.encode("utf-8")), **meta},
        "agents": list(agents),
        "results": [],
    }
    if not execute:
        return report
    root = Path(tempfile.mkdtemp(prefix="docich-compare-"))
    try:
        for index, agent in enumerate(agents):
            # エージェントごとに別の隔離先（telemetry を段ごとに読み分ける）。
            env = isolated_env(os.environ if base_env is None else base_env, root / f"agent{index}")
            report["results"].append(_run_one(spec, agent, prompt, env, timeout=timeout, timeout_sec=timeout_sec))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return report


# ---- output ---------------------------------------------------------------

def _cell(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", "\\|") or "-"


def render_markdown(report: dict, *, show_preview: bool = False, preview_chars: int = 80) -> str:
    prompt = report["prompt"]
    lines = [f"# {report['corner']} ({report['label']})", "",
             f"- timeout: {report.get('timeout')}s per agent / {report.get('timeout_sec')}s overall",
             f"- prompt: {prompt['chars']} chars / {prompt['bytes']} bytes, records={prompt.get('records')}"
             f", window={prompt.get('window_seconds')}s, research_material={prompt.get('research_material')}",
             f"- archive: {prompt.get('archive_path')}",
             "- agents: " + ", ".join(report["agents"])]
    if report["dry_run"]:
        lines += ["", "dry-run: LLM は呼んでいません（実行するには --execute）。"]
        return "\n".join(lines) + "\n"
    lines += ["", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for row in report["results"]:
        lines.append("| " + " | ".join(_cell(row.get(key)) for key in COLUMNS) + " |")
    if show_preview:
        for row in report["results"]:
            lines += ["", f"## {row['agent']}"]
            if not row.get("slides"):
                lines.append("(スライドなし)")
            for index, slide in enumerate(row.get("slides", [])):
                speech = slide["speech"] if preview_chars <= 0 else slide["speech"][:preview_chars]
                lines.append(f"- [{index}] {slide['title']}: {speech}")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corner", choices=sorted(CORNERS), default="jiji_news")
    parser.add_argument("--agents", default=",".join(DEFAULT_AGENTS),
                        help="カンマ区切り。各エージェントを単独で 1 回ずつ呼ぶ")
    parser.add_argument("--archive-path", help="速報アーカイブ JSONL（省略時は config の soren_root から）")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--max-records", type=int, default=DEFAULT_MAX_RECORDS)
    parser.add_argument("--window-seconds", type=int, default=None)
    parser.add_argument("--timeout", type=int, default=None,
                        help="1 エージェントの上限秒（既定は本番と同じ。Direct HTTP は別に 45 秒の上限がある）")
    parser.add_argument("--timeout-sec", type=float, default=None, help="1 回の呼び出し全体の上限秒")
    parser.add_argument("--execute", action="store_true", help="実 LLM を呼ぶ（無ければドライラン）")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--show-preview", action="store_true")
    parser.add_argument("--preview-chars", type=int, default=80, help="speech の表示文字数（0 で全文）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 1 <= args.max_records <= 50:
        print("--max-records は 1〜50", file=sys.stderr)
        return 2
    if args.timeout is not None and not 1 <= args.timeout <= 300:
        print("--timeout は 1〜300", file=sys.stderr)
        return 2
    if args.timeout_sec is not None and not 1 <= args.timeout_sec <= 360:
        print("--timeout-sec は 1〜360", file=sys.stderr)
        return 2
    agents = [item.strip() for item in args.agents.split(",") if item.strip()]
    if not agents:
        print("--agents が空です", file=sys.stderr)
        return 2
    try:
        report = compare(corner=args.corner, agents=agents, args=args, execute=args.execute)
    except (CompareError, jiji.JijiNewsBriefingError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        if not args.show_preview:
            for row in report["results"]:
                row.pop("slides", None)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report, show_preview=args.show_preview, preview_chars=args.preview_chars), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
