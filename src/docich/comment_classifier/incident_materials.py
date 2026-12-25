#!/usr/bin/env python3
"""Repair material for auto-filed stream-bug Issues, readable without VM access.

Most agents that pick up these Issues work from a plain clone and cannot open
the production VM.  This module supplies what they would otherwise have to log
in for:

- ``brief_lines``: the game on screen, the reviewed source paths behind it and
  behind the symptom, the commit production was running, and recent commits to
  those paths.  Cheap; embedded when the Issue is created.
- ``main``: started detached after filing.  It runs the existing read-only
  diagnostics collector and appends one comment made only of the fixed enums,
  bounded ids and numbers that ``corner_health`` / ``hanjuku_live_status``
  already publish.  Nothing here changes production, and the raw collector
  output is never posted.

Every step is best effort: missing material is named as missing, never guessed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:  # also started directly by ``spawn``
    sys.path.insert(0, str(ROOT / "src"))
from docich import hanjuku_family  # noqa: E402

REPO_URL = "https://github.com/azumag/docich"
GIT_TIMEOUT_SECONDS = 3
COLLECT_TIMEOUT_SECONDS = 60
GH_TIMEOUT_SECONDS = 20
MAX_COLLECT_BYTES = 1024 * 1024
MAX_ISSUES = 4
MAX_PATHS = 14
MAX_MATCHES = 8
MAX_COMMITS = 8

_GAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_.:/=,+-]{1,240}\Z")
_WORKER = re.compile(r"[a-z0-9_-]{1,48}\Z")
_DECISION = re.compile(r"[a-z_]{1,64}\Z")

# Where to start reading for each symptom.  tests assert that these exist.
SYMPTOM_PATHS = {
    "audio": ("scripts/audio/audio_worker.sh", "src/docich/outbound_queue_state.py",
              "src/docich/pulse_volume.py", "src/docich/bgm_owner.py"),
    "video": ("src/docich/stream_supervisor.py", "src/docich/stream_encoder_command.py",
              "src/docich/presentation.py", "src/docich/broadcast_view.py",
              "src/docich/broadcast_event_overlay.py"),
    "comment": ("scripts/comment/comment.sh", "scripts/comment/chat_worker.sh",
                "src/docich/comment", "src/docich/captions.py"),
    "worker": ("src/docich/supervise.py", "src/docich/watchdog.py",
               "src/docich/corner_rotation.py", "src/docich/game_switch.py"),
    "other": ("src/docich/corner_rotation.py", "src/docich/game_switch.py"),
}
# Games whose sources do not follow the ``<stem>*`` naming.
GAME_PATHS = {
    hanjuku_family.ORIGINAL: ("src/docich/hanjuku", "src/docich/hanjuku_policy.py",
                     "src/docich/hanjuku_bot.py", "brains/hanjuku",
                     "config/games/hanjuku-hero.toml"),
    hanjuku_family.SPEEDRUN: ("src/docich/hanjuku_speedrun", "brains/hanjuku_speedrun",
                         "tests/hanjuku_speedrun", "config/games/hanjuku-speedrun.toml"),
    "sorengame": ("games/soviet_now", "src/docich/adapters/soren.py",
                  "config/games/sorengame.toml"),
}
GAME_NOTES = {
    hanjuku_family.ORIGINAL: ("通常版の戦略コードは `config/hanjuku_freeze.json` で凍結中の場合がある。"
                     "`frozen: true` なら戦略は変更せず、配信・復旧側だけを直す（AGENTS.md §13）。"),
    "sorengame": ("ゲーム本体は submodule `games/soviet_now`（azumag/soviet_now）。"
                  "そちらで修正・マージしてから docich の参照を更新する。"),
}
STEM_ALIASES = {"yosou": "yoso", "ai-civilization-observer": "ai_civ"}


def _load(name: str):
    path = ROOT / "ops" / "vm_actions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"docich_incident_{name}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def active_game(path: str | None) -> str | None:
    """Main-screen game id from the canonical switch state, or ``None``."""
    if not path:
        return None
    try:
        active = json.loads(Path(path).read_text(encoding="utf-8")).get("active")
    except (OSError, ValueError, AttributeError):
        return None
    game = active.get("game") if isinstance(active, dict) else None
    return game if isinstance(game, str) and _GAME.fullmatch(game) else None


def game_paths(game: str | None, root: Path = ROOT) -> tuple[str, ...]:
    if not game or not _GAME.fullmatch(game):
        return ()
    if game in GAME_PATHS:
        return tuple(path for path in GAME_PATHS[game] if (root / path).exists())
    stem = re.sub(r"-(?:view|corner)\Z", "", game)
    stem = STEM_ALIASES.get(stem, stem.replace("-", "_"))
    found = []
    for pattern in (f"src/docich/{stem}*", f"src/docich/adapters/{stem}*",
                    f"brains/{game}", f"config/games/{game}.toml", f"tests/test_{stem}*.py"):
        matches = sorted(path.relative_to(root).as_posix() for path in root.glob(pattern))
        # A long alphabetical list hides the entry points; name the glob instead.
        found += matches if len(matches) <= MAX_MATCHES else [pattern]
    return tuple(found[:MAX_PATHS])


def _git(args, root: Path = ROOT) -> str:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                              text=True, timeout=GIT_TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def brief_lines(symptoms, game: str | None, *, root: Path = ROOT, git=None,
                include_commit_log: bool = True) -> list[str]:
    """Markdown built from repository facts only; contains no viewer input."""
    git = git or (lambda args: _git(args, root))
    game = game if game and _GAME.fullmatch(game) else None
    from_game = list(game_paths(game, root))
    from_symptom = [path for name in symptoms for path in SYMPTOM_PATHS.get(name, ())]
    paths = list(dict.fromkeys(from_game + from_symptom))
    lines = ["### 修正の手がかり（VM に入れなくても使える材料）", "",
             f"- 検出時のメイン画面: `{game or '取得できず'}`"]
    head = git(["rev-parse", "HEAD"])
    if _SHA.fullmatch(head):
        lines.append(f"- 本番 checkout のコミット: [`{head[:12]}`]({REPO_URL}/commit/{head})"
                     "（ここから main までに直っていないかを先に確認する）")
    else:
        lines.append("- 本番 checkout のコミット: 取得できず")
    if from_game:
        lines.append("- 画面のゲームのコード: " + ", ".join(f"`{p}`" for p in from_game))
    if from_symptom:
        lines.append("- 症状から見るコード: "
                     + ", ".join(f"`{p}`" for p in dict.fromkeys(from_symptom)))
    if game in GAME_NOTES:
        lines.append("- 注意: " + GAME_NOTES[game])
    log = git(["log", f"-{MAX_COMMITS}", "--format=%h %cI %s", "--", *paths]) \
        if paths and include_commit_log else ""
    if log:
        # Fenced so "(#123)" does not leave a backlink on every listed PR.
        lines += ["", "関連コードの直近の変更（検出時に本番へ入っていたもの）:", "",
                  "```text", *[line[:160].replace("```", "'''") for line in log.splitlines()],
                  "```"]
    lines += [
        "", "外側からの追加確認:",
        "- 10分ごとの公開監視ログ: `gh run list --workflow vm-corner-monitor.yml` で検出時刻に近い"
        " run を選び、`gh run view <run-id> --log | grep -E 'snapshot|sampler'`",
        "- 検出直後の稼働状態は、取得できればこの Issue のコメントに自動で追記される",
        "", "完了条件:",
        "- 報告された症状の原因を、上の材料かコードで特定し、回帰テストを付けた PR を出す",
        "- 材料が足りず特定できないときは推測で直さず、何が足りないかをこの Issue に書く"
        "（VM を操作できる担当が補う）",
    ]
    return lines


def collect(soren_root: str) -> dict | None:
    """Run the reviewed read-only collector with the gateway's minimal env."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp",
           "PYTHONPATH": str(ROOT / "src")}
    try:
        done = subprocess.run(
            [sys.executable, str(ROOT / "ops/vm_actions/collect_diagnostics.py"), soren_root],
            stdin=subprocess.DEVNULL, capture_output=True, env=env, cwd="/tmp",
            timeout=COLLECT_TIMEOUT_SECONDS, check=False)
        if done.returncode != 0 or len(done.stdout) > MAX_COLLECT_BYTES:
            return None
        data = json.loads(done.stdout.decode("utf-8"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _names(value) -> str:
    names = [n for n in value if isinstance(n, str) and _WORKER.fullmatch(n)] \
        if isinstance(value, list) else []
    return ", ".join(names[:12]) or "なし"


def _count(value) -> str:
    return str(value) if type(value) is int and 0 <= value < 10**9 else "不明"


def diagnostics_body(document: dict, *, captured: str) -> str | None:
    """Fixed projection of one diagnostics document, or ``None`` if unusable."""
    health = _load("corner_health").assess(document)
    if health.get("available") is not True:
        return None
    lines = ["### 検出直後の本番状態（自動追記）", "",
             f"取得時刻: `{captured}`。読み取り専用の診断から、固定の状態名と数値だけを載せています。"
             "`-1` と `unknown` は取得できなかった値です。", ""]
    rows = [*health.get("abnormal", ()), *health.get("rotation", ())]
    lines.append(f"- コーナー・ローテーションの異常判定: {len(rows)} 件"
                 "（内訳は `[corner]` / `[corner rotation]` のアラート Issue）")
    workers = document.get("workers")
    if isinstance(workers, dict):
        lines.append(f"- worker: 稼働 {_count(workers.get('running'))} / "
                     f"{_count(workers.get('expected'))}、必須で停止中: "
                     f"{_names(workers.get('required_down'))}、一時停止中: "
                     f"{_names(workers.get('paused'))}")
    ai = document.get("ai")
    if isinstance(ai, dict):
        lines.append("- 直近15分の AI 生成: " + "、".join(
            f"{label} {_count(ai.get(key))}" for label, key in (
                ("試行", "attempts_15m"), ("失敗", "failures_15m"),
                ("全候補失敗", "all_failed_15m"), ("レート制限", "rate_limits_15m"))))
    # The board dump of a Soren deadline incident is long and digit-encoded for
    # Actions logs; the public monitor log keeps it.
    state = [f"{key}: {value}" for key, value in health["snapshot"].items()
             if key not in {"deadline_incident", "stream_history"}
             and _TOKEN.fullmatch(str(value))]
    lines += ["", "```text", *state, "```"]
    history = health["snapshot"].get("stream_history")
    if isinstance(history, str) and history:
        entries = [e for e in history.split(",") if _TOKEN.fullmatch(e)][:15]
        lines += ["", "配信エンコーダと送出の1分履歴（何秒前 / encoder / relay / bitrate / fps / "
                  "speed / dup / drop / 送信待ち / 再送）:", "", "```text", *entries, "```"]
    lines += _hanjuku_lines(document, health["snapshot"].get("active_game"))
    return "\n".join(lines) + "\n"


def _hanjuku_lines(document: dict, game) -> list[str]:
    if not hanjuku_family.is_hanjuku(game):
        return []
    status = _load("hanjuku_live_status")
    try:
        view = status.project({"diagnostics": document})
    except ValueError:
        return []
    lines = ["", "半熟英雄の進行:", "", "```text",
             f"tactical: {view['status']} chapter={view['chapter'] or 'unknown'} "
             f"age_sec={'unknown' if view['age_sec'] is None else view['age_sec']}",
             " ".join(f"{name}={status._field_token(view['field'].get(name))}"
                      for name in status.FIELD_TOKENS)]
    policy = document["hanjuku_tactical"].get("policy")
    recent = policy.get("recent_decisions") if isinstance(policy, dict) else None
    names = [row["decision"] for row in recent if isinstance(row, dict)
             and isinstance(row.get("decision"), str)
             and _DECISION.fullmatch(row["decision"])] if isinstance(recent, list) else []
    if names:
        lines.append("recent_decisions: " + " -> ".join(names[-8:]))
    lines.append("```")
    if names:
        lines.append("判断名はそのままコード検索に使えます。")
    return lines


SCAN_REJECTION_BODY = (
    "### 検出直後の本番状態（自動追記）\n\n"
    "投稿前スキャンで除外されたため、診断本文は省略しました。"
    "公開監視ログ（`vm-corner-monitor.yml`）を参照してください。\n"
)


def _secret_scanner():
    try:
        return _load("secret_scan")
    except Exception:
        return None


def _scan_rejects(scanner, body: str) -> bool:
    if scanner is None:
        return True
    try:
        return bool(scanner.scan_text(body, strict=True))
    except Exception:
        return True


def append_comment(repo: str, issues, body: str, *, run=subprocess.run) -> int:
    """Post a scanned body, or a fixed omission notice, to each Issue."""
    scanner = _secret_scanner()
    if scanner is None:
        # The fixed notice is compile-time constant, but the posting rule still
        # requires the pre-post scan.  Without the scanner there is no safe
        # comment to post at all.
        return 0
    if _scan_rejects(scanner, body):
        # The detached caller cannot otherwise distinguish a scanner rejection
        # from a transport failure.  This fixed notice carries no untrusted
        # input; scan it too whenever the scanner itself is available.
        body = SCAN_REJECTION_BODY
        if scanner is not None and _scan_rejects(scanner, body):
            return 0
    posted = 0
    fd, path = tempfile.mkstemp(prefix="jev-bug-diag-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(body)
        for number in issues:
            try:
                done = run(["gh", "issue", "comment", str(number), "--repo", repo,
                            "--body-file", path], capture_output=True,
                           timeout=GH_TIMEOUT_SECONDS, check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            posted += done.returncode == 0
    finally:
        os.unlink(path)
    return posted


def spawn(repo: str, issues, soren_root: str, *, popen=subprocess.Popen) -> bool:
    """Append diagnostics from a detached process so replies are not delayed."""
    numbers = [str(n) for n in issues if type(n) is int and n > 0][:MAX_ISSUES]
    if not numbers or not soren_root or not Path(soren_root).is_dir():
        return False
    try:
        popen([sys.executable, str(Path(__file__).resolve()), "--repo", repo,
               "--soren-root", soren_root, "--issues", ",".join(numbers)],
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Append diagnostics to filed bug Issues.")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--issues", required=True, help="comma-separated Issue numbers")
    parser.add_argument("--soren-root", required=True)
    args = parser.parse_args(argv)
    issues = [value for value in args.issues.split(",") if value.isdigit()][:MAX_ISSUES]
    if not _REPO.fullmatch(args.repo) or not issues:
        return 2
    captured = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    document = collect(args.soren_root)
    body = diagnostics_body(document, captured=captured) if document else None
    if body is None:
        body = ("### 検出直後の本番状態（自動追記）\n\n"
                f"`{captured}` に診断を試みましたが取得できませんでした。"
                "公開監視ログ（`vm-corner-monitor.yml`）を参照してください。\n")
    return 0 if append_comment(args.repo, issues, body) == len(issues) else 1


if __name__ == "__main__":
    raise SystemExit(main())
