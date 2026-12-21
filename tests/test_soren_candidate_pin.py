from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / ".github" / "scripts" / "soren_candidate_pin.py"
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import soren_candidate_pin as pin_mod  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def init_repo(path: Path) -> None:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "ci@example.invalid")
    git(path, "config", "user.name", "CI Test")
    git(path, "config", "commit.gpgsign", "false")


FAKE_SCANNER = '''
class QueueError(Exception):
    pass

def load_decide_hasher(repo_root):
    return lambda path: "0" * 64

def scan_manifests(repo_root, experiments_dir, compute_hash):
    manifests = {}
    deferred = []
    for path in sorted(experiments_dir.glob("*.json")):
        if "bad" in path.read_text():
            deferred.append({"error": "bad_manifest"})
            continue
        manifests[str(path)] = {"experiment": path.stem, "candidate_path": repo_root / "candidates" / "x.py"}
    return manifests, deferred

def lint_candidate(repo_root, strategy_file, candidate):
    return None
'''


def write_scanner_fixture(repo: Path) -> None:
    (repo / "tools").mkdir()
    (repo / "tools" / "ab_repo_queue.py").write_text(FAKE_SCANNER)
    (repo / "extract_decide_hash.py").write_text("def compute_hash(path):\n    return '0' * 64\n")
    (repo / "strategy.py").write_text("def decide(state):\n    return []\n")


def run_pin(docich: Path, upstream: Path, workdir: Path, body: Path) -> dict:
    cp = subprocess.run(
        [sys.executable, str(PIN), "--docich-root", str(docich), "--upstream-url", str(upstream),
         "--workdir", str(workdir), "--body-file", str(body)],
        text=True, capture_output=True, check=False,
    )
    assert cp.returncode == 0, cp.stderr
    return json.loads(cp.stdout)


def make_docich(path: Path, pin: str) -> None:
    init_repo(path)
    (path / "games").mkdir()
    git(path, "update-index", "--add", "--cacheinfo", f"160000,{pin},games/soviet_now")
    git(path, "commit", "-q", "-m", "pin")


def test_allowlisted_forward_candidate_update_is_validated(tmp_path):
    upstream = tmp_path / "upstream"
    init_repo(upstream)
    write_scanner_fixture(upstream)
    old = commit(upstream, "base")

    (upstream / "candidates").mkdir()
    (upstream / "experiments").mkdir()
    (upstream / "candidates" / "x.py").write_text("def decide(state):\n    return []\n")
    (upstream / "experiments" / "x.json").write_text('{"ok": true}\n')
    new = commit(upstream, "candidate")

    docich = tmp_path / "docich"
    make_docich(docich, old)
    body = tmp_path / "body.md"
    result = run_pin(docich, upstream, tmp_path / "work", body)

    assert result["action"] == "update", result
    assert result["old"] == old and result["new"] == new
    assert result["files"] == ["candidates/x.py", "experiments/x.json"]
    assert result["experiments"] == ["x"]
    assert "GitHub Actions は VM に接続せず" in body.read_text()


def test_runtime_change_is_blocked_from_candidate_automation(tmp_path):
    upstream = tmp_path / "upstream"
    init_repo(upstream)
    write_scanner_fixture(upstream)
    old = commit(upstream, "base")
    (upstream / "tools" / "ab_repo_queue.py").write_text(FAKE_SCANNER + "\n# changed\n")
    new = commit(upstream, "runtime")

    docich = tmp_path / "docich"
    make_docich(docich, old)
    result = run_pin(docich, upstream, tmp_path / "work", tmp_path / "body.md")

    assert result["action"] == "blocked", result
    assert any(x.startswith("non_allowlisted_path:tools/") for x in result["errors"])
    assert result["new"] == new


def test_invalid_manifest_is_fail_closed(tmp_path):
    upstream = tmp_path / "upstream"
    init_repo(upstream)
    write_scanner_fixture(upstream)
    old = commit(upstream, "base")
    (upstream / "candidates").mkdir()
    (upstream / "experiments").mkdir()
    (upstream / "candidates" / "x.py").write_text("def decide(state):\n    return []\n")
    (upstream / "experiments" / "bad.json").write_text('{"bad": true}\n')
    commit(upstream, "bad candidate")

    docich = tmp_path / "docich"
    make_docich(docich, old)
    result = run_pin(docich, upstream, tmp_path / "work", tmp_path / "body.md")

    assert result["action"] == "blocked", result
    assert "invalid_automation_manifest" in result["reason"]


def test_non_forward_upstream_is_refused(tmp_path):
    upstream = tmp_path / "upstream"
    init_repo(upstream)
    write_scanner_fixture(upstream)
    old = commit(upstream, "base")
    (upstream / "forward.txt").write_text("forward\n")
    first = commit(upstream, "forward")
    git(upstream, "reset", "--hard", "-q", old)
    (upstream / "diverged.txt").write_text("diverged\n")
    diverged = commit(upstream, "diverged")
    docich = tmp_path / "docich"
    make_docich(docich, first)
    result = run_pin(docich, upstream, tmp_path / "work", tmp_path / "body.md")
    assert result["action"] == "blocked", result
    assert result["reason"] == "non_forward_upstream_main"
    assert result["new"] == diverged


def test_forward_history_deepens_past_initial_shallow_window(tmp_path):
    upstream = tmp_path / "upstream"
    init_repo(upstream)
    old = None
    for i in range(80):
        (upstream / "f.txt").write_text(f"{i}\n")
        sha = commit(upstream, f"c{i}")
        if i == 5:
            old = sha
    new = sha
    history = tmp_path / "history"
    pin_mod.init_fetch_repo(history, str(upstream))
    pin_mod.fetch_forward_history(history, old, new)
