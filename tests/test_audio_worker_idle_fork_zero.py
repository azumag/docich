"""Fork-zero regression tests for audio_worker idle tick helpers (PR 5).

Covers:
- scripts/comment/comment_lib.sh: orphan comment playing recovery and ordered
  queue file discovery
- scripts/comment/comment.sh: get_comment_backlog_counts
- scripts/radio/radio_state.sh: _play_deferred_radio_queue_once and stale
  deferred playing recovery
"""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
COMMENT_LIB = REPO_ROOT / "scripts" / "comment" / "comment_lib.sh"
COMMENT_SH = REPO_ROOT / "scripts" / "comment" / "comment.sh"
RADIO_STATE = REPO_ROOT / "scripts" / "radio" / "radio_state.sh"

SHIM_NAMES = ("pgrep", "ls", "wc", "tr", "find", "sort", "cut", "head")
DEFAULT_BASH = shutil.which("bash") or "/bin/bash"
BIN_BASH = "/bin/bash" if os.access("/bin/bash", os.X_OK) else DEFAULT_BASH


def _resolve_binaries() -> dict[str, str]:
    resolved: dict[str, str] = {}
    for name in SHIM_NAMES:
        found = shutil.which(name)
        resolved[name] = os.path.realpath(found) if found else f"/usr/bin/{name}"
    return resolved


REAL_BINARIES = _resolve_binaries()


def _write_shim(path: Path, real_binary: str, log_path: Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        f"printf 'call %s\\n' \"$*\" >> {shlex.quote(str(log_path))}\n"
        f"exec {shlex.quote(real_binary)} \"$@\"\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _write_pgrep_shim(path: Path, real_binary: str, log_path: Path) -> None:
    # The real BSD pgrep on macOS does not implement -c, so emulate the
    # controlled result used by tests while keeping an opt-in real exec path.
    path.write_text(
        "#!/bin/sh\n"
        f"printf 'call %s\\n' \"$*\" >> {shlex.quote(str(log_path))}\n"
        'if [ "${SHIM_PGREP_FORWARD:-0}" = "1" ]; then\n'
        f"  exec {shlex.quote(real_binary)} \"$@\"\n"
        "fi\n"
        'case " $* " in\n'
        '  *" -c "*|*" -fc "*|*" -cf "*|*" -lc "*|*" -cl "*)\n'
        '    printf \'%s\\n\' "${SHIM_PGREP_COUNT:-0}"\n'
        "    exit 0\n"
        "    ;;\n"
        "esac\n"
        'if [ "${SHIM_PGREP_ACTIVE:-0}" = "1" ]; then\n'
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _extract_function(path: Path, name: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    starts = [
        index
        for index, line in enumerate(lines)
        if line.startswith(f"{name}() {{")
    ]
    if len(starts) != 1:
        raise AssertionError(
            f"expected exactly one definition of {name} in {path}, "
            f"found {len(starts)}"
        )
    start = starts[0]
    end = next(
        index
        for index in range(start + 1, len(lines))
        if lines[index].rstrip("\r\n") == "}"
    )
    return "".join(lines[start : end + 1])


def _functions_from(path: Path, names: tuple[str, ...]) -> str:
    return "".join(_extract_function(path, name) for name in names)


COMMENT_RECOVER_FUNCTIONS = _functions_from(
    COMMENT_LIB,
    (
        "_recover_orphan_comment_playing_file",
        "_recover_orphan_comment_playing_files",
    ),
)
COMMENT_RECOVER_STUBS = (
    "_comment_weather_audio_managed() { return 1; }\n"
    "_comment_weather_audio_sidecar_path() { printf '%s.weather_audio.json' "
    '"${1%.playing}"; }\n'
)

COMMENT_BACKLOG_FUNCTIONS = _functions_from(
    COMMENT_SH, ("get_comment_backlog_counts",)
)

COMMENT_ORDERED_FUNCTIONS = _functions_from(
    COMMENT_LIB, ("_comment_queue_ordered_files", "_comment_queue_priority")
)
COMMENT_PRIORITY_STUB = (
    "_comment_playback_context_label() {\n"
    '\tcase "${1:-}" in\n'
    "\t*soren91_ranking_comment*) printf '%s' \"soren91:ranking_comment\" ;;\n"
    "\t*soren91_midgame_comment*) printf '%s' \"soren91:midgame_comment\" ;;\n"
    "\t*) printf '%s' \"comment\" ;;\n"
    "\tesac\n"
    "}\n"
)

RADIO_FUNCTIONS = _functions_from(
    RADIO_STATE,
    ("_radio_recover_stale_deferred_playing", "_play_deferred_radio_queue_once"),
)
RADIO_STUBS = (
    "_radio_cleanup_orphan_render_artifacts() { :; }\n"
    "_program_corner_active() { return 1; }\n"
    "log() { printf '%s\\n' \"$*\" >> \"$T_LOG_FILE\"; }\n"
    "get_comment_backlog_counts() { printf '0 0\\n'; }\n"
    "_radio_voicevox_speaker_override() { return 0; }\n"
    "_radio_ready_wav_path() { printf '%s' \"$T_READY_WAV\"; }\n"
    "_radio_start_deferred_render_if_needed() { "
    "printf '%s\\n' \"$1\" >> \"$T_SELECTED_LOG\"; }\n"
)


class AudioWorkerIdleForkZeroTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.shim_dir = self.work / "shim-bin"
        self.shim_dir.mkdir()
        self.logs = {
            name: self.work / f"{name}.log" for name in SHIM_NAMES
        }
        for name, log_path in self.logs.items():
            log_path.write_text("", encoding="utf-8")
            if name == "pgrep":
                _write_pgrep_shim(
                    self.shim_dir / name, REAL_BINARIES[name], log_path
                )
            else:
                _write_shim(self.shim_dir / name, REAL_BINARIES[name], log_path)
        self.env = {
            "PATH": os.pathsep.join(
                [str(self.shim_dir), os.environ.get("PATH", "/usr/bin:/bin")]
            ),
            "HOME": str(self.work),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": str(self.work),
            "SHIM_PGREP_ACTIVE": "0",
            "SHIM_PGREP_COUNT": "1",
        }

    # ------------------------------------------------------------------
    # Harness helpers
    # ------------------------------------------------------------------

    def reset_logs(self) -> None:
        for log_path in self.logs.values():
            log_path.write_text("", encoding="utf-8")

    def log_lines(self, name: str) -> list[str]:
        return [
            line
            for line in self.logs[name].read_text(encoding="utf-8").splitlines()
            if line
        ]

    def run_shell(
        self,
        body: str,
        *,
        functions: str = "",
        shell: str | None = None,
        cwd: Path | None = None,
        env_extra: dict[str, str] | None = None,
        failglob: bool = False,
        timeout: int = 20,
    ) -> subprocess.CompletedProcess[str]:
        self.reset_logs()
        env = self.env.copy()
        if env_extra:
            env.update({key: str(value) for key, value in env_extra.items()})
        lines = ["set -euo pipefail"]
        if functions:
            lines.append(functions.rstrip("\n"))
        if failglob:
            lines.append("shopt -s failglob")
        lines.append(body.rstrip("\n"))
        script = "\n".join(lines) + "\n"
        return subprocess.run(
            [shell or DEFAULT_BASH, "-c", script, "harness"],
            cwd=str(cwd or self.work),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )

    def make_case(self, name: str) -> Path:
        case_dir = self.work / "cases" / name
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "tmp" / ".say_queue").mkdir(parents=True, exist_ok=True)
        return case_dir

    @staticmethod
    def read_text(path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    @staticmethod
    def set_age(path: Path, age_seconds: int) -> None:
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))

    def make_old_file(self, path: Path, content: str = "body\n") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self.set_age(path, 3600)
        return path

    def run_recover(
        self,
        cwd: Path,
        *,
        queue: Path | None,
        active: str = "0",
        shell: str | None = None,
        failglob: bool = False,
        body_extra: str = "",
    ) -> subprocess.CompletedProcess[str]:
        env_extra = {"SHIM_PGREP_ACTIVE": active}
        if queue is not None:
            env_extra["COMMENT_QUEUE_DIR"] = str(queue)
        body = body_extra + "_recover_orphan_comment_playing_files\n"
        if failglob:
            body += (
                "if shopt -q failglob; then printf 'FAILGLOB=on\\n'; "
                "else printf 'FAILGLOB=off\\n'; fi\n"
            )
        return self.run_shell(
            body,
            functions=COMMENT_RECOVER_FUNCTIONS + COMMENT_RECOVER_STUBS,
            shell=shell,
            cwd=cwd,
            env_extra=env_extra,
            failglob=failglob,
        )

    def run_backlog(
        self,
        *,
        queue: Path | None,
        cwd: Path | None = None,
        shell: str | None = None,
        failglob: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        env_extra = {}
        if queue is not None:
            env_extra["COMMENT_QUEUE_DIR"] = str(queue)
        body = "get_comment_backlog_counts\n"
        if failglob:
            body += (
                "if shopt -q failglob; then printf 'FAILGLOB=on\\n'; "
                "else printf 'FAILGLOB=off\\n'; fi\n"
            )
        return self.run_shell(
            body,
            functions=COMMENT_BACKLOG_FUNCTIONS,
            shell=shell,
            cwd=cwd,
            env_extra=env_extra,
            failglob=failglob,
        )

    def run_ordered(
        self,
        *,
        queue: Path | None,
        cwd: Path | None = None,
        shell: str | None = None,
        failglob: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        env_extra = {}
        if queue is not None:
            env_extra["COMMENT_QUEUE_DIR"] = str(queue)
        body = "_comment_queue_ordered_files\n"
        if failglob:
            body += (
                "if shopt -q failglob; then printf 'FAILGLOB=on\\n'; "
                "else printf 'FAILGLOB=off\\n'; fi\n"
            )
        return self.run_shell(
            body,
            functions=COMMENT_ORDERED_FUNCTIONS + COMMENT_PRIORITY_STUB,
            shell=shell,
            cwd=cwd,
            env_extra=env_extra,
            failglob=failglob,
        )

    def run_radio(
        self,
        case_dir: Path,
        *,
        queue: Path | None,
        use_default_queue: bool = False,
        shell: str | None = None,
        failglob: bool = False,
        stale_sec: str = "30",
        count: str = "1",
        active: str = "0",
    ) -> tuple[subprocess.CompletedProcess[str], list[str], str]:
        log_file = case_dir / "radio.log"
        selected_file = case_dir / "selected.log"
        log_file.write_text("", encoding="utf-8")
        selected_file.write_text("", encoding="utf-8")
        env_extra = {
            "T_LOG_FILE": str(log_file),
            "T_SELECTED_LOG": str(selected_file),
            "T_READY_WAV": str(case_dir / "missing_ready.wav"),
            "RADIO_STATE_STALE_SEC": stale_sec,
            "SHIM_PGREP_COUNT": count,
            "SHIM_PGREP_ACTIVE": active,
        }
        if not use_default_queue and queue is not None:
            env_extra["RADIO_DEFERRED_QUEUE_DIR"] = str(queue)
        body = "_play_deferred_radio_queue_once\n"
        if failglob:
            body += (
                "if shopt -q failglob; then printf 'FAILGLOB=on\\n'; "
                "else printf 'FAILGLOB=off\\n'; fi\n"
            )
        result = self.run_shell(
            body,
            functions=RADIO_FUNCTIONS + RADIO_STUBS,
            shell=shell,
            cwd=case_dir,
            env_extra=env_extra,
            failglob=failglob,
        )
        selected = [
            line
            for line in selected_file.read_text(encoding="utf-8").splitlines()
            if line
        ]
        return result, selected, log_file.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # 1. _recover_orphan_comment_playing_files
    # ------------------------------------------------------------------

    def test_recover_orphan_absent_empty_and_txt_only_skip_pgrep_and_find(
        self,
    ) -> None:
        for label in ("absent", "empty", "txt_only", "default_cwd"):
            with self.subTest(case=label):
                case_dir = self.make_case(f"recover-idle-{label}")
                if label == "default_cwd":
                    queue = case_dir / "tmp" / ".comment_queue"
                    queue.mkdir(parents=True)
                    (queue / "comment_x.txt").write_text("x\n", encoding="utf-8")
                    result = self.run_recover(case_dir, queue=None)
                else:
                    queue = case_dir / "queue"
                    if label == "empty":
                        queue.mkdir()
                    elif label == "txt_only":
                        queue.mkdir()
                        (queue / "comment_x.txt").write_text(
                            "x\n", encoding="utf-8"
                        )
                    result = self.run_recover(case_dir, queue=queue)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(self.log_lines("pgrep"), [], label)
                self.assertEqual(self.log_lines("find"), [], label)

    def test_recover_orphan_active_say_enqueue_leaves_playing_untouched(
        self,
    ) -> None:
        case_dir = self.make_case("recover-active")
        queue = case_dir / "queue"
        playing = self.make_old_file(queue / "comment_active.playing")
        result = self.run_recover(case_dir, queue=queue, active="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        pgrep_logs = self.log_lines("pgrep")
        self.assertEqual(len(pgrep_logs), 1, pgrep_logs)
        self.assertIn("say_enqueue.sh --no-preempt", pgrep_logs[0])
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "comment_active.txt").exists())
        debug_log = self.read_text(case_dir / "tmp" / ".say_queue" / "debug.log")
        self.assertNotIn("リカバリ", debug_log)
        self.assertEqual(self.log_lines("find"), [])

    def test_recover_orphan_inactive_old_playing_returns_to_txt_and_logs_pid(
        self,
    ) -> None:
        case_dir = self.make_case("recover-old")
        queue = case_dir / "queue"
        playing = self.make_old_file(
            queue / "comment_[1] old.playing", "old body\n"
        )
        result = self.run_recover(case_dir, queue=queue, active="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("unbound variable", result.stderr)
        self.assertFalse(playing.exists())
        recovered_txt = queue / "comment_[1] old.txt"
        self.assertEqual(recovered_txt.read_text(encoding="utf-8"), "old body\n")
        debug_log = self.read_text(case_dir / "tmp" / ".say_queue" / "debug.log")
        self.assertIn("リカバリ:", debug_log)
        self.assertIn("PID=", debug_log)
        self.assertIn(str(recovered_txt), debug_log)
        self.assertNotIn("PID=]", debug_log)

    def test_recover_orphan_fresh_playing_is_not_recovered(self) -> None:
        case_dir = self.make_case("recover-fresh")
        queue = case_dir / "queue"
        queue.mkdir()
        playing = queue / "comment_fresh.playing"
        playing.write_text("fresh\n", encoding="utf-8")
        result = self.run_recover(case_dir, queue=queue, active="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(len(self.log_lines("pgrep")), 1)
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "comment_fresh.txt").exists())
        debug_log = self.read_text(case_dir / "tmp" / ".say_queue" / "debug.log")
        self.assertNotIn("リカバリ", debug_log)

    def test_recover_orphan_mv_failure_does_not_abort_under_set_e(self) -> None:
        case_dir = self.make_case("recover-mv-fail")
        queue = case_dir / "queue"
        playing = self.make_old_file(queue / "comment_mv.playing")
        result = self.run_recover(
            case_dir,
            queue=queue,
            active="0",
            body_extra="mv() { return 1; }\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "comment_mv.txt").exists())
        debug_log = self.read_text(case_dir / "tmp" / ".say_queue" / "debug.log")
        self.assertNotIn("リカバリ", debug_log)

    def test_recover_orphan_failglob_empty_and_playing(self) -> None:
        with self.subTest(case="empty"):
            case_dir = self.make_case("recover-failglob-empty")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_recover(
                case_dir, queue=queue, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("FAILGLOB=on", result.stdout)
            self.assertEqual(len(self.log_lines("pgrep")), 1)
            self.assertEqual(len(self.log_lines("find")), 1)

        with self.subTest(case="playing"):
            case_dir = self.make_case("recover-failglob-playing")
            queue = case_dir / "queue"
            old_playing = self.make_old_file(queue / "comment_old.playing")
            hidden_playing = self.make_old_file(queue / ".hidden.playing")
            result = self.run_recover(
                case_dir, queue=queue, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("FAILGLOB=on", result.stdout)
            self.assertFalse(old_playing.exists())
            self.assertTrue((queue / "comment_old.txt").exists())
            self.assertTrue(hidden_playing.exists())
            self.assertFalse((queue / ".hidden.txt").exists())
            debug_log = self.read_text(
                case_dir / "tmp" / ".say_queue" / "debug.log"
            )
            self.assertIn("リカバリ:", debug_log)

    # ------------------------------------------------------------------
    # 2. get_comment_backlog_counts
    # ------------------------------------------------------------------

    def test_backlog_absent_empty_and_unrelated_paths_return_zero_zero(
        self,
    ) -> None:
        with self.subTest(case="absent"):
            case_dir = self.make_case("backlog-absent")
            missing = case_dir / "queue"
            result = self.run_backlog(queue=missing)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, "0 0\n")
            for name in ("ls", "find", "wc", "tr"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="empty"):
            case_dir = self.make_case("backlog-empty")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_backlog(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "0 0\n")
            for name in ("ls", "find", "wc", "tr"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="unrelated"):
            case_dir = self.make_case("backlog-unrelated")
            queue = case_dir / "queue"
            queue.mkdir()
            for name in (
                "notes.txt",
                ".comment_hidden.txt",
                ".comment_hidden.playing",
                "comment_noext",
            ):
                (queue / name).write_text("x\n", encoding="utf-8")
            result = self.run_backlog(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "0 0\n")
            for name in ("ls", "find", "wc", "tr"):
                self.assertEqual(self.log_lines(name), [], name)

    def test_backlog_counts_files_symlinks_and_broken_symlinks_without_forks(
        self,
    ) -> None:
        case_dir = self.make_case("backlog-files")
        queue = case_dir / "queue"
        queue.mkdir()
        targets = case_dir / "targets"
        targets.mkdir()
        (targets / "real.txt").write_text("real\n", encoding="utf-8")
        (targets / "real.playing").write_text("real\n", encoding="utf-8")
        for name in (
            "comment_a.txt",
            "comment_b.txt",
            "comment_p1.playing",
            ".comment_hidden.txt",
            ".comment_hidden.playing",
            "other.txt",
        ):
            (queue / name).write_text("x\n", encoding="utf-8")
        (queue / "comment_link.txt").symlink_to(targets / "real.txt")
        (queue / "comment_link.playing").symlink_to(targets / "real.playing")
        (queue / "comment_broken.txt").symlink_to(targets / "missing.txt")
        (queue / "comment_broken.playing").symlink_to(
            targets / "missing.playing"
        )
        result = self.run_backlog(queue=queue)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, "4 3\n")
        for name in ("ls", "find", "wc", "tr"):
            self.assertEqual(self.log_lines(name), [], name)

    def test_backlog_directory_mix_falls_back_to_ls(self) -> None:
        with self.subTest(case="txt_directory"):
            case_dir = self.make_case("backlog-dir-txt")
            queue = case_dir / "queue"
            queue.mkdir()
            (queue / "comment_a.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_2.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_dir.txt").mkdir()
            (queue / "comment_p.playing").write_text("x\n", encoding="utf-8")
            result = self.run_backlog(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            # Old ls fallback counts mixed directory operands and headers.
            self.assertEqual(result.stdout, "4 1\n")
            self.assertEqual(len(self.log_lines("ls")), 2)
            self.assertEqual(len(self.log_lines("wc")), 2)
            self.assertEqual(len(self.log_lines("tr")), 2)
            self.assertEqual(self.log_lines("find"), [])

        with self.subTest(case="playing_directory"):
            case_dir = self.make_case("backlog-dir-playing")
            queue = case_dir / "queue"
            queue.mkdir()
            (queue / "comment_a.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_dir.playing").mkdir()
            result = self.run_backlog(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "1 0\n")
            self.assertEqual(len(self.log_lines("ls")), 2)

    def test_backlog_failglob_uses_find_instead_of_ls(self) -> None:
        with self.subTest(case="empty"):
            case_dir = self.make_case("backlog-failglob-empty")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_backlog(
                queue=queue, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertTrue(result.stdout.startswith("0 0\n"), result.stdout)
            self.assertIn("FAILGLOB=on", result.stdout)
            self.assertEqual(len(self.log_lines("find")), 2)
            self.assertEqual(len(self.log_lines("wc")), 2)
            self.assertEqual(len(self.log_lines("tr")), 2)
            self.assertEqual(self.log_lines("ls"), [])

        with self.subTest(case="files"):
            case_dir = self.make_case("backlog-failglob-files")
            queue = case_dir / "queue"
            queue.mkdir()
            targets = case_dir / "targets"
            targets.mkdir()
            (targets / "real.txt").write_text("x\n", encoding="utf-8")
            for name in ("comment_a.txt", "comment_b.txt"):
                (queue / name).write_text("x\n", encoding="utf-8")
            (queue / "comment_p.playing").write_text("x\n", encoding="utf-8")
            (queue / "comment_link.txt").symlink_to(targets / "real.txt")
            (queue / "comment_dir.txt").mkdir()
            result = self.run_backlog(queue=queue, failglob=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertTrue(result.stdout.startswith("4 1\n"), result.stdout)
            self.assertEqual(self.log_lines("ls"), [])

    def test_backlog_quoted_paths_with_spaces_and_brackets(self) -> None:
        with self.subTest(case="custom_queue_dir"):
            case_dir = self.make_case("backlog-bracket-custom")
            queue = case_dir / "queue dir [1] a b"
            queue.mkdir()
            (queue / "comment_[1] a b.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_x y.playing").write_text("x\n", encoding="utf-8")
            result = self.run_backlog(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "1 1\n")
            for name in ("ls", "find", "wc", "tr"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="default_queue_in_bracket_cwd"):
            case_dir = self.work / "cases" / "cwd dir [1] a b"
            case_dir.mkdir(parents=True, exist_ok=True)
            (case_dir / "tmp" / ".say_queue").mkdir(
                parents=True, exist_ok=True
            )
            queue = case_dir / "tmp" / ".comment_queue"
            queue.mkdir()
            (queue / "comment_[1] a b.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_y z.playing").write_text("x\n", encoding="utf-8")
            result = self.run_backlog(queue=None, cwd=case_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "1 1\n")

        with self.subTest(case="missing_bracket_dir_not_glob"):
            case_dir = self.make_case("backlog-bracket-missing")
            decoy = case_dir / "missing 1 dir"
            decoy.mkdir()
            (decoy / "comment_decoy.txt").write_text("x\n", encoding="utf-8")
            missing = case_dir / "missing [1] dir"
            result = self.run_backlog(queue=missing)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "0 0\n")
            for name in ("ls", "find", "wc", "tr"):
                self.assertEqual(self.log_lines(name), [], name)

    # ------------------------------------------------------------------
    # 3. _comment_queue_ordered_files
    # ------------------------------------------------------------------

    def test_ordered_files_absent_empty_played_hashes_and_symlinks_no_forks(
        self,
    ) -> None:
        with self.subTest(case="absent"):
            case_dir = self.make_case("ordered-absent")
            result = self.run_ordered(queue=case_dir / "queue")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            for name in ("find", "sort", "cut"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="empty"):
            case_dir = self.make_case("ordered-empty")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_ordered(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            for name in ("find", "sort", "cut"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="played_hashes_only"):
            case_dir = self.make_case("ordered-played")
            queue = case_dir / "queue"
            queue.mkdir()
            (queue / "played_hashes.txt").write_text("hash\n", encoding="utf-8")
            result = self.run_ordered(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            for name in ("find", "sort", "cut"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="symlinks_only"):
            case_dir = self.make_case("ordered-links")
            queue = case_dir / "queue"
            queue.mkdir()
            targets = case_dir / "targets"
            targets.mkdir()
            (targets / "real.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_link.txt").symlink_to(targets / "real.txt")
            (queue / "comment_broken.txt").symlink_to(
                targets / "missing.txt"
            )
            (queue / "dot.link.txt").symlink_to(targets / "real.txt")
            result = self.run_ordered(queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            for name in ("find", "sort", "cut"):
                self.assertEqual(self.log_lines(name), [], name)

    def test_ordered_files_sorts_priority_and_includes_dotfiles(self) -> None:
        case_dir = self.make_case("ordered-sort")
        queue = case_dir / "queue"
        queue.mkdir()
        targets = case_dir / "targets"
        targets.mkdir()
        (targets / "real.txt").write_text("x\n", encoding="utf-8")
        for name in (
            "z_soren91_ranking_comment.txt",
            "a_soren91_ranking_comment.txt",
            "a_soren91_midgame_comment.txt",
            "b_other.txt",
            ".hidden.txt",
            "played_hashes.txt",
        ):
            (queue / name).write_text("x\n", encoding="utf-8")
        (queue / "c_link.txt").symlink_to(targets / "real.txt")
        (queue / "dir.txt").mkdir()
        result = self.run_ordered(queue=queue)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        expected = [
            str(queue / "a_soren91_ranking_comment.txt"),
            str(queue / "z_soren91_ranking_comment.txt"),
            str(queue / "a_soren91_midgame_comment.txt"),
            str(queue / ".hidden.txt"),
            str(queue / "b_other.txt"),
        ]
        self.assertEqual(result.stdout.splitlines(), expected)
        self.assertEqual(len(self.log_lines("find")), 1)
        self.assertEqual(len(self.log_lines("sort")), 1)
        self.assertEqual(len(self.log_lines("cut")), 1)
        for name in ("ls", "wc", "tr", "head"):
            self.assertEqual(self.log_lines(name), [], name)

    def test_ordered_files_failglob_handles_empty_and_candidates(self) -> None:
        with self.subTest(case="empty"):
            case_dir = self.make_case("ordered-failglob-empty")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_ordered(queue=queue, failglob=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, "FAILGLOB=on\n")
            self.assertEqual(len(self.log_lines("find")), 1)
            self.assertEqual(len(self.log_lines("sort")), 1)
            self.assertEqual(len(self.log_lines("cut")), 1)

        with self.subTest(case="candidates"):
            case_dir = self.make_case("ordered-failglob-files")
            queue = case_dir / "queue"
            queue.mkdir()
            for name in (
                "b_other.txt",
                ".hidden.txt",
                "a_soren91_midgame_comment.txt",
                "played_hashes.txt",
            ):
                (queue / name).write_text("x\n", encoding="utf-8")
            result = self.run_ordered(queue=queue, failglob=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    str(queue / "a_soren91_midgame_comment.txt"),
                    str(queue / ".hidden.txt"),
                    str(queue / "b_other.txt"),
                    "FAILGLOB=on",
                ],
            )

    # ------------------------------------------------------------------
    # 4. _play_deferred_radio_queue_once
    # ------------------------------------------------------------------

    def test_radio_absent_empty_and_irrelevant_files_skip_all_forks(
        self,
    ) -> None:
        with self.subTest(case="absent"):
            case_dir = self.make_case("radio-absent")
            queue = case_dir / "deferred"
            result, selected, _ = self.run_radio(case_dir, queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(selected, [])
            for name in ("pgrep", "ls", "sort", "head", "find"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="empty"):
            case_dir = self.make_case("radio-empty")
            queue = case_dir / "deferred"
            queue.mkdir()
            result, selected, _ = self.run_radio(case_dir, queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(selected, [])
            for name in ("pgrep", "ls", "sort", "head", "find"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="irrelevant_files"):
            case_dir = self.make_case("radio-irrelevant")
            queue = case_dir / "deferred"
            queue.mkdir()
            (queue / "notes.txt").write_text("x\n", encoding="utf-8")
            (queue / ".radio_hidden.txt").write_text("x\n", encoding="utf-8")
            result, selected, _ = self.run_radio(case_dir, queue=queue)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(selected, [])
            for name in ("pgrep", "ls", "sort", "head", "find"):
                self.assertEqual(self.log_lines(name), [], name)

        with self.subTest(case="default_queue_dir"):
            case_dir = self.make_case("radio-default-dir")
            (case_dir / "tmp" / ".radio_deferred_queue").mkdir(
                parents=True, exist_ok=True
            )
            result, selected, _ = self.run_radio(
                case_dir, queue=None, use_default_queue=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(selected, [])
            for name in ("pgrep", "ls", "sort", "head", "find"):
                self.assertEqual(self.log_lines(name), [], name)

    def test_radio_stale_playing_recovers_and_selects_txt_same_tick(self) -> None:
        case_dir = self.make_case("radio-stale")
        queue = case_dir / "deferred"
        playing = self.make_old_file(
            queue / "radio_1_2_test_x.playing", "radio body\n"
        )
        result, selected, radio_log = self.run_radio(
            case_dir, queue=queue, stale_sec="30", count="1", active="0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        recovered = queue / "radio_1_2_test_x.txt"
        self.assertFalse(playing.exists())
        self.assertTrue(recovered.exists())
        self.assertEqual(recovered.read_text(encoding="utf-8"), "radio body\n")
        self.assertEqual(selected, [str(recovered)])
        pgrep_logs = self.log_lines("pgrep")
        self.assertEqual(len(pgrep_logs), 2, pgrep_logs)
        self.assertIn("say_enqueue.sh", pgrep_logs[0])
        self.assertIn(
            "say_enqueue.sh.*radio_1_2_test_x.playing", pgrep_logs[1]
        )
        self.assertIn("stale playing復帰:", radio_log)
        self.assertIn("radio_1_2_test_x.txt", radio_log)
        self.assertGreaterEqual(len(self.log_lines("ls")), 1)
        self.assertGreaterEqual(len(self.log_lines("sort")), 1)
        self.assertGreaterEqual(len(self.log_lines("head")), 1)

    def test_radio_stale_playing_with_existing_txt_is_removed_and_txt_selected(
        self,
    ) -> None:
        case_dir = self.make_case("radio-stale-existing")
        queue = case_dir / "deferred"
        playing = self.make_old_file(queue / "radio_1_2_test_x.playing")
        existing = queue / "radio_1_2_test_x.txt"
        existing.write_text("existing\n", encoding="utf-8")
        result, selected, radio_log = self.run_radio(
            case_dir, queue=queue, stale_sec="30", count="1", active="0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertFalse(playing.exists())
        self.assertTrue(existing.exists())
        self.assertEqual(selected, [str(existing)])
        self.assertIn("stale playing削除:", radio_log)

    def test_radio_stale_playing_active_say_enqueue_is_skipped_without_ls(
        self,
    ) -> None:
        case_dir = self.make_case("radio-stale-active")
        queue = case_dir / "deferred"
        playing = self.make_old_file(queue / "radio_1_2_test_x.playing")
        result, selected, radio_log = self.run_radio(
            case_dir, queue=queue, stale_sec="30", count="1", active="1"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "radio_1_2_test_x.txt").exists())
        self.assertEqual(selected, [])
        self.assertEqual(len(self.log_lines("pgrep")), 2)
        for name in ("ls", "sort", "head"):
            self.assertEqual(self.log_lines(name), [], name)
        self.assertIn("スキップ:", radio_log)

    def test_radio_fresh_playing_only_skips_ls_sort_head(self) -> None:
        case_dir = self.make_case("radio-fresh")
        queue = case_dir / "deferred"
        queue.mkdir()
        playing = queue / "radio_1_2_test_x.playing"
        playing.write_text("fresh\n", encoding="utf-8")
        result, selected, _ = self.run_radio(
            case_dir, queue=queue, stale_sec="30", count="1", active="0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "radio_1_2_test_x.txt").exists())
        self.assertEqual(selected, [])
        self.assertEqual(len(self.log_lines("pgrep")), 1)
        self.assertEqual(self.log_lines("find"), [])
        for name in ("ls", "sort", "head"):
            self.assertEqual(self.log_lines(name), [], name)

    def test_radio_pgrep_count_over_limit_skips_before_recovery(self) -> None:
        case_dir = self.make_case("radio-over-limit")
        queue = case_dir / "deferred"
        playing = self.make_old_file(queue / "radio_1_2_test_x.playing")
        result, selected, radio_log = self.run_radio(
            case_dir, queue=queue, stale_sec="30", count="4", active="0"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(playing.exists())
        self.assertFalse((queue / "radio_1_2_test_x.txt").exists())
        self.assertEqual(selected, [])
        self.assertEqual(len(self.log_lines("pgrep")), 1)
        for name in ("ls", "sort", "head", "find"):
            self.assertEqual(self.log_lines(name), [], name)
        self.assertIn("プロセス過多", radio_log)

    def test_radio_failglob_handles_empty_and_stale_playing(self) -> None:
        with self.subTest(case="empty"):
            case_dir = self.make_case("radio-failglob-empty")
            queue = case_dir / "deferred"
            queue.mkdir()
            result, selected, _ = self.run_radio(
                case_dir, queue=queue, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, "FAILGLOB=on\n")
            self.assertEqual(selected, [])
            self.assertEqual(len(self.log_lines("pgrep")), 1)
            self.assertEqual(len(self.log_lines("find")), 2)
            self.assertEqual(self.log_lines("ls"), [])
            self.assertEqual(len(self.log_lines("sort")), 1)
            self.assertEqual(len(self.log_lines("head")), 1)

        with self.subTest(case="stale"):
            case_dir = self.make_case("radio-failglob-stale")
            queue = case_dir / "deferred"
            playing = self.make_old_file(
                queue / "radio_1_2_test_x.playing", "radio body\n"
            )
            result, selected, radio_log = self.run_radio(
                case_dir, queue=queue, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(result.stdout, "FAILGLOB=on\n")
            recovered = queue / "radio_1_2_test_x.txt"
            self.assertFalse(playing.exists())
            self.assertTrue(recovered.exists())
            self.assertEqual(selected, [str(recovered)])
            self.assertEqual(len(self.log_lines("pgrep")), 2)
            self.assertEqual(self.log_lines("ls"), [])
            self.assertEqual(len(self.log_lines("find")), 2)
            self.assertIn("stale playing復帰:", radio_log)

    # ------------------------------------------------------------------
    # 5. /bin/bash (macOS bash 3.2) compatibility
    # ------------------------------------------------------------------

    def test_bin_bash_runs_major_cases_under_set_euo_pipefail(self) -> None:
        shell = BIN_BASH

        with self.subTest(case="recover"):
            case_dir = self.make_case("binbash-recover")
            queue = case_dir / "queue"
            playing = self.make_old_file(queue / "comment_binbash.playing")
            result = self.run_recover(
                case_dir, queue=queue, active="0", shell=shell
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertFalse(playing.exists())
            self.assertTrue((queue / "comment_binbash.txt").exists())

        with self.subTest(case="recover_failglob"):
            case_dir = self.make_case("binbash-recover-fg")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_recover(
                case_dir, queue=queue, shell=shell, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("FAILGLOB=on", result.stdout)

        with self.subTest(case="backlog_files"):
            case_dir = self.make_case("binbash-backlog")
            queue = case_dir / "queue"
            queue.mkdir()
            targets = case_dir / "targets"
            targets.mkdir()
            (targets / "real.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_a.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_link.txt").symlink_to(targets / "real.txt")
            (queue / "comment_broken.playing").symlink_to(
                targets / "missing.playing"
            )
            result = self.run_backlog(queue=queue, shell=shell)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "2 1\n")

        with self.subTest(case="backlog_directory_fallback"):
            case_dir = self.make_case("binbash-backlog-dir")
            queue = case_dir / "queue"
            queue.mkdir()
            (queue / "comment_a.txt").write_text("x\n", encoding="utf-8")
            (queue / "comment_dir.txt").mkdir()
            result = self.run_backlog(queue=queue, shell=shell)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "3 0\n")

        with self.subTest(case="backlog_failglob"):
            case_dir = self.make_case("binbash-backlog-fg")
            queue = case_dir / "queue"
            queue.mkdir()
            (queue / "comment_a.txt").write_text("x\n", encoding="utf-8")
            result = self.run_backlog(
                queue=queue, shell=shell, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(
                result.stdout.startswith("1 0\n"), result.stdout
            )

        with self.subTest(case="ordered_files"):
            case_dir = self.make_case("binbash-ordered")
            queue = case_dir / "queue"
            queue.mkdir()
            for name in (
                "b_other.txt",
                ".hidden.txt",
                "a_soren91_ranking_comment.txt",
                "played_hashes.txt",
            ):
                (queue / name).write_text("x\n", encoding="utf-8")
            result = self.run_ordered(queue=queue, shell=shell)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    str(queue / "a_soren91_ranking_comment.txt"),
                    str(queue / ".hidden.txt"),
                    str(queue / "b_other.txt"),
                ],
            )

        with self.subTest(case="ordered_failglob"):
            case_dir = self.make_case("binbash-ordered-fg")
            queue = case_dir / "queue"
            queue.mkdir()
            result = self.run_ordered(
                queue=queue, shell=shell, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "FAILGLOB=on\n")

        with self.subTest(case="radio_stale"):
            case_dir = self.make_case("binbash-radio-stale")
            queue = case_dir / "deferred"
            playing = self.make_old_file(queue / "radio_1_2_test_x.playing")
            result, selected, _ = self.run_radio(
                case_dir, queue=queue, shell=shell
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            recovered = queue / "radio_1_2_test_x.txt"
            self.assertFalse(playing.exists())
            self.assertEqual(selected, [str(recovered)])

        with self.subTest(case="radio_fresh_and_failglob"):
            case_dir = self.make_case("binbash-radio-fresh")
            queue = case_dir / "deferred"
            queue.mkdir()
            (queue / "radio_1_2_test_x.playing").write_text(
                "fresh\n", encoding="utf-8"
            )
            result, selected, _ = self.run_radio(
                case_dir, queue=queue, shell=shell
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(selected, [])
            for name in ("ls", "sort", "head"):
                self.assertEqual(self.log_lines(name), [], name)

            case_dir = self.make_case("binbash-radio-fg")
            queue = case_dir / "deferred"
            queue.mkdir()
            result, selected, _ = self.run_radio(
                case_dir, queue=queue, shell=shell, failglob=True
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertIn("FAILGLOB=on", result.stdout)
            self.assertEqual(selected, [])

    def test_recover_orphan_weather_managed_unset_queue_dir_under_set_eu(self) -> None:
        case_dir = self.make_case("recover-weather-unset-dir")
        default_queue = case_dir / "tmp" / ".comment_queue"
        default_queue.mkdir(parents=True, exist_ok=True)
        (case_dir / "tmp" / ".say_queue").mkdir(parents=True, exist_ok=True)
        orphan = default_queue / "comment_weather.playing"
        orphan.write_text("weather\n", encoding="utf-8")
        sidecar = default_queue / "comment_weather.meta.json"
        sidecar.write_text("{}\n", encoding="utf-8")
        old_ts = time.time() - 120
        os.utime(orphan, (old_ts, old_ts))

        # Stub python3 to record --queue-dir and return 0
        py_args_log = case_dir / "py_args.log"
        script = "\n".join([
            "set -euo pipefail",
            f"cd {shlex.quote(str(case_dir))}",
            "unset COMMENT_QUEUE_DIR _cp_my_pid",
            f"export PATH={shlex.quote(str(self.shim_dir))}:$PATH",
            "pgrep() { return 1; }",
            "_comment_weather_audio_managed() { return 0; }",
            f"_comment_weather_audio_sidecar_path() {{ printf '%s' {shlex.quote(str(sidecar))}; }}",
            f"python3() {{ printf '%s\\n' \"$*\" >> {shlex.quote(str(py_args_log))}; return 0; }}",
            COMMENT_RECOVER_FUNCTIONS,
            "_recover_orphan_comment_playing_files",
        ])
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertFalse(orphan.exists())
        self.assertFalse(sidecar.exists())
        self.assertFalse((default_queue / "comment_weather.txt").exists())
        self.assertIn("--queue-dir tmp/.comment_queue", py_args_log.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # 6. Static checks
    # ------------------------------------------------------------------

    def test_static_no_shopt_toggle_added(self) -> None:
        import re

        expected_failglob_queries = {
            COMMENT_LIB: 3,
            COMMENT_SH: 1,
            RADIO_STATE: 3,
        }
        for path, expected_count in expected_failglob_queries.items():
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertNotRegex(text, r"\bshopt\s+-[su]\b")
                self.assertEqual(
                    len(re.findall(r"shopt\s+-q\s+failglob\b", text)),
                    expected_count,
                )


if __name__ == "__main__":
    unittest.main()
