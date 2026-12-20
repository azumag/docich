"""Fork-zero regression tests for scripts/audio/say_enqueue.sh (PR 4).

Covers per-second heartbeat/ownership checks, comment backlog checks, and
_wait_for_player_pid epoch handling without command-substitution forks.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "audio" / "say_enqueue.sh"
SCRIPT_LINES = SCRIPT_PATH.read_text(encoding="utf-8").splitlines(keepends=True)

HELPER_FUNCTIONS = (
    "_say_now_epoch_into",
    "_say_now_epoch",
    "_say_file_content_equals",
)
LOCK_OWNER_FUNCTIONS = HELPER_FUNCTIONS + (
    "_is_lock_owner",
    "_is_voicevox_synth_lock_owner",
)
HEARTBEAT_FUNCTIONS = LOCK_OWNER_FUNCTIONS + (
    "_touch_lock_heartbeat",
    "_touch_voicevox_synth_lock_heartbeat",
)
QUEUE_FUNCTIONS = (
    "_has_pending_comment_queue",
    "_comment_backlog_pending",
)
WAIT_FUNCTIONS = HEARTBEAT_FUNCTIONS + ("_wait_for_player_pid",)
CHANGED_FUNCTIONS = (
    "_is_lock_owner",
    "_touch_lock_heartbeat",
    "_is_voicevox_synth_lock_owner",
    "_touch_voicevox_synth_lock_heartbeat",
    "_has_pending_comment_queue",
    "_comment_backlog_pending",
    "_wait_for_player_pid",
)
TARGET_FUNCTIONS = HELPER_FUNCTIONS + CHANGED_FUNCTIONS

PRINTF_WITHOUT_TIME_FORMAT_STUB = (
    "printf() {\n"
    "  local _arg\n"
    '  for _arg in "$@"; do\n'
    '    case "$_arg" in\n'
    "    *'%('*) return 1 ;;\n"
    "    esac\n"
    "  done\n"
    '  builtin printf "$@"\n'
    "}\n"
)


def _function_span(name: str) -> tuple[int, int]:
    starts = [
        i
        for i, line in enumerate(SCRIPT_LINES)
        if line.startswith(f"{name}() {{")
    ]
    if len(starts) != 1:
        raise AssertionError(
            f"expected exactly one definition of {name}, found {len(starts)}"
        )
    start = starts[0]
    end = next(
        i
        for i in range(start + 1, len(SCRIPT_LINES))
        if SCRIPT_LINES[i] == "}\n"
    )
    return start, end


def extract_shell_function(name: str) -> str:
    start, end = _function_span(name)
    return "".join(SCRIPT_LINES[start : end + 1])


def _bash_version(shell: str) -> tuple[int, int]:
    try:
        result = subprocess.run(
            [shell, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except OSError:
        return (0, 0)
    match = re.search(
        r"version (\d+)\.(\d+)",
        (result.stdout or "") + (result.stderr or ""),
    )
    if not match:
        return (0, 0)
    return int(match.group(1)), int(match.group(2))


def _find_modern_bash() -> str | None:
    candidates = [
        shutil.which("bash"),
        "/opt/homebrew/bin/bash",
        "/usr/local/bin/bash",
        "/usr/bin/bash",
        "/bin/bash",
    ]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            continue
        resolved = os.path.realpath(candidate)
        if resolved in seen or not os.access(resolved, os.X_OK):
            continue
        seen.add(resolved)
        if _bash_version(resolved) >= (4, 2):
            return resolved
    return None


def _resolve_binaries() -> dict[str, str]:
    resolved: dict[str, str] = {}
    for name in ("cat", "date", "ls"):
        found = shutil.which(name)
        resolved[name] = os.path.realpath(found) if found else f"/bin/{name}"
    return resolved


DEFAULT_BASH = shutil.which("bash") or "/bin/bash"
MODERN_BASH = _find_modern_bash()
BIN_BASH = "/bin/bash" if os.access("/bin/bash", os.X_OK) else DEFAULT_BASH
REAL_BINARIES = _resolve_binaries()


class SayEnqueueForkZeroTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.shell = MODERN_BASH or DEFAULT_BASH
        self.modern_shell = _bash_version(self.shell) >= (4, 2)
        self.shim_dir = self.work / "shim-bin"
        self.shim_dir.mkdir()
        self.case_root = self.work / "case"
        self.case_root.mkdir()
        self.logs = {
            name: self.work / f"{name}.log" for name in ("cat", "date", "ls")
        }
        for name, log_path in self.logs.items():
            log_path.write_text("", encoding="utf-8")
            self._write_shim(self.shim_dir / name, REAL_BINARIES[name], log_path)
        self.env = {
            "PATH": os.pathsep.join(
                [str(self.shim_dir), os.environ.get("PATH", "/usr/bin:/bin")]
            ),
            "HOME": str(self.work),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TMPDIR": str(self.work),
        }

    @staticmethod
    def _write_shim(path: Path, real_binary: str, log_path: Path) -> None:
        path.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log_path))}\n"
            f"exec {shlex.quote(real_binary)} \"$@\"\n",
            encoding="utf-8",
        )
        path.chmod(0o755)

    def run_shell(
        self,
        body: str,
        *,
        functions: tuple[str, ...] = (),
        shell: str | None = None,
        cwd: Path | None = None,
        env_extra: dict[str, str] | None = None,
        reset_logs: bool = True,
        timeout: int = 20,
    ) -> subprocess.CompletedProcess[str]:
        if reset_logs:
            for log_path in self.logs.values():
                log_path.write_text("", encoding="utf-8")
        env = self.env.copy()
        if env_extra:
            env.update({key: str(value) for key, value in env_extra.items()})
        lines = ["set -euo pipefail"]
        lines.extend(
            extract_shell_function(name).rstrip("\n") for name in functions
        )
        lines.append(body.rstrip("\n"))
        script = "\n".join(lines) + "\n"
        return subprocess.run(
            [shell or self.shell, "-c", script, "harness"],
            cwd=str(cwd or self.case_root),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )

    def log_lines(self, name: str) -> list[str]:
        return [
            line
            for line in self.logs[name].read_text(encoding="utf-8").splitlines()
            if line
        ]

    @staticmethod
    def parse_kv(stdout: str) -> dict[str, str]:
        parsed: dict[str, str] = {}
        for line in stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                parsed[key] = value
        return parsed

    def assert_no_script_forks(
        self, result: subprocess.CompletedProcess[str], *, date_zero: bool = True
    ) -> None:
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])
        if date_zero:
            self.assertEqual(self.log_lines("date"), [])

    # ------------------------------------------------------------------
    # 1. Epoch helpers
    # ------------------------------------------------------------------

    @unittest.skipUnless(
        MODERN_BASH, "requires bash >= 4.2 for builtin printf %(%s)T"
    )
    def test_epoch_helpers_use_builtin_printf_without_forks(self) -> None:
        body = (
            "_say_now_epoch\n"
            'target=""\n'
            "_say_now_epoch_into target\n"
            'printf \'TARGET=%s\\n\' "$target"\n'
        )
        result = self.run_shell(
            body, functions=HELPER_FUNCTIONS, shell=MODERN_BASH
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_script_forks(result)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 2, result.stdout)
        self.assertRegex(lines[0], r"^[0-9]+$")
        self.assertTrue(lines[1].startswith("TARGET="), lines)
        target = lines[1].split("=", 1)[1]
        self.assertRegex(target, r"^[0-9]+$")
        now = int(time.time())
        self.assertLess(abs(int(lines[0]) - now), 30)
        self.assertLess(abs(int(target) - now), 30)

    def test_epoch_helpers_do_not_leak_global_variables(self) -> None:
        body = (
            "unset _say_epoch __say_epoch_val __say_epoch_target "
            "local_target global_target 2>/dev/null || true\n"
            'global_target=""\n'
            "_say_now_epoch >/dev/null\n"
            "_say_now_epoch_into global_target\n"
            "caller() {\n"
            '  local local_target=""\n'
            "  _say_now_epoch_into local_target\n"
            '  printf \'LOCAL=%s\\n\' "$local_target"\n'
            "}\n"
            "caller\n"
            'printf \'GLOBAL=%s\\n\' "$global_target"\n'
            'if [ "${_say_epoch+x}" = x ]; then printf \'LEAK=%s\\n\' _say_epoch; fi\n'
            'if [ "${__say_epoch_val+x}" = x ]; then printf \'LEAK=%s\\n\' __say_epoch_val; fi\n'
            'if [ "${__say_epoch_target+x}" = x ]; then printf \'LEAK=%s\\n\' __say_epoch_target; fi\n'
            'if [ "${local_target+x}" = x ]; then printf \'LEAK=%s\\n\' local_target; fi\n'
        )
        result = self.run_shell(body, functions=HELPER_FUNCTIONS)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("LEAK=", result.stdout)
        values = self.parse_kv(result.stdout)
        self.assertRegex(values.get("LOCAL", ""), r"^[0-9]+$")
        self.assertRegex(values.get("GLOBAL", ""), r"^[0-9]+$")
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])
        if self.modern_shell:
            self.assertEqual(self.log_lines("date"), [])

    def test_epoch_helpers_fallback_runs_date_once_when_printf_format_unsupported(
        self,
    ) -> None:
        result = self.run_shell(
            PRINTF_WITHOUT_TIME_FORMAT_STUB
            + 'target=""\n'
            + "_say_now_epoch_into target\n"
            + 'printf \'TARGET=%s\\n\' "$target"\n',
            functions=HELPER_FUNCTIONS,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertTrue(result.stdout.strip().startswith("TARGET="), result.stdout)
        target = result.stdout.strip().split("=", 1)[1]
        self.assertRegex(target, r"^[0-9]+$")
        self.assertEqual(self.log_lines("date"), ["+%s"])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

        result = self.run_shell(
            PRINTF_WITHOUT_TIME_FORMAT_STUB + "_say_now_epoch\n",
            functions=HELPER_FUNCTIONS,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout.strip(), r"^[0-9]+$")
        self.assertEqual(self.log_lines("date"), ["+%s"])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

    # ------------------------------------------------------------------
    # 2. /bin/bash (macOS 3.2) under set -euo pipefail
    # ------------------------------------------------------------------

    def test_bin_bash_set_euo_pipefail_epoch_helpers_fallback_without_unbound_variable(
        self,
    ) -> None:
        shell = BIN_BASH
        version = _bash_version(shell)

        result = self.run_shell(
            "_say_now_epoch\n", functions=HELPER_FUNCTIONS, shell=shell
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("unbound variable", result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout.strip(), r"^[0-9]+$")
        if version < (4, 2):
            self.assertEqual(self.log_lines("date"), ["+%s"])
        else:
            self.assertEqual(self.log_lines("date"), [])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

        body = (
            "caller() {\n"
            '  local target=""\n'
            "  _say_now_epoch_into target\n"
            '  printf \'TARGET=%s\\n\' "$target"\n'
            "}\n"
            "caller\n"
        )
        result = self.run_shell(body, functions=HELPER_FUNCTIONS, shell=shell)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("unbound variable", result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout.strip(), r"^TARGET=[0-9]+$")
        if version < (4, 2):
            self.assertEqual(self.log_lines("date"), ["+%s"])
        else:
            self.assertEqual(self.log_lines("date"), [])

        # Explicitly simulate the legacy fallback under /bin/bash as well.
        result = self.run_shell(
            PRINTF_WITHOUT_TIME_FORMAT_STUB + "_say_now_epoch\n",
            functions=HELPER_FUNCTIONS,
            shell=shell,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("unbound variable", result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout.strip(), r"^[0-9]+$")
        self.assertEqual(self.log_lines("date"), ["+%s"])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

        result = self.run_shell(
            PRINTF_WITHOUT_TIME_FORMAT_STUB
            + "caller() {\n"
            + '  local target=""\n'
            + "  _say_now_epoch_into target\n"
            + '  printf \'TARGET=%s\\n\' "$target"\n'
            + "}\n"
            + "caller\n",
            functions=HELPER_FUNCTIONS,
            shell=shell,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("unbound variable", result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout.strip(), r"^TARGET=[0-9]+$")
        self.assertEqual(self.log_lines("date"), ["+%s"])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

    # ------------------------------------------------------------------
    # 3. File content equality and lock ownership
    # ------------------------------------------------------------------

    def _assert_file_equals(
        self, path: Path, expected: str, *, match: bool, label: str
    ) -> None:
        result = self.run_shell(
            "rc=0\n"
            '_say_file_content_equals "$T_PATH" "$T_EXPECTED" || rc=$?\n'
            'printf \'RC=%s\\n\' "$rc"\n',
            functions=("_say_file_content_equals",),
            env_extra={"T_PATH": str(path), "T_EXPECTED": expected},
        )
        prefix = f"{label}: "
        self.assertEqual(result.returncode, 0, prefix + result.stderr)
        self.assertEqual(result.stderr, "", prefix)
        self.assertEqual(
            result.stdout.strip(),
            f"RC={0 if match else 1}",
            prefix + result.stdout,
        )
        self.assertEqual(self.log_lines("cat"), [], prefix)
        self.assertEqual(self.log_lines("date"), [], prefix)
        self.assertEqual(self.log_lines("ls"), [], prefix)

    def test_say_file_content_equals_handles_newlines_symlinks_and_failures_without_cat_fork(
        self,
    ) -> None:
        base = self.work / "equals"
        base.mkdir()

        def make_file(name: str, data: bytes) -> Path:
            path = base / name
            path.write_bytes(data)
            return path

        for label, data, expected in (
            ("lf", b"owner\n", "owner"),
            ("no_lf", b"owner", "owner"),
            ("multi_lf", b"owner\n\n\n", "owner"),
            ("embedded_newline", b"owner\nsecond\n", "owner\nsecond"),
            ("backslash_literal", b"own\\er", "own\\er"),
            ("empty_empty", b"", ""),
        ):
            with self.subTest(case=label):
                path = make_file(f"match_{label}", data)
                self._assert_file_equals(
                    path, expected, match=True, label=label
                )

        with self.subTest(case="absent_empty"):
            self._assert_file_equals(
                base / "match_absent_empty",
                "",
                match=True,
                label="absent_empty",
            )

        target = make_file("symlink_target", b"owner\n")
        link = base / "symlink_owner"
        link.symlink_to(target)
        with self.subTest(case="symlink_match"):
            self._assert_file_equals(
                link, "owner", match=True, label="symlink_match"
            )

        for label, data, expected in (
            ("empty", b"", "owner"),
            ("other", b"other\n", "owner"),
            ("trailing_space", b"owner \n", "owner"),
            ("trailing_tab", b"owner\t\n", "owner"),
            ("crlf", b"owner\r\n", "owner"),
            ("multiline", b"owner\nother\n", "owner"),
            ("backslash_trailing", b"owner\\\n", "owner"),
            ("backslash_prefix", b"\\owner\n", "owner"),
        ):
            with self.subTest(case=label):
                path = make_file(f"mismatch_{label}", data)
                self._assert_file_equals(
                    path, expected, match=False, label=label
                )

        with self.subTest(case="absent"):
            self._assert_file_equals(
                base / "mismatch_absent",
                "owner",
                match=False,
                label="absent",
            )

        with self.subTest(case="directory"):
            directory = base / "mismatch_directory"
            directory.mkdir()
            self._assert_file_equals(
                directory, "owner", match=False, label="directory"
            )

        with self.subTest(case="broken_symlink"):
            broken = base / "mismatch_broken_symlink"
            broken.symlink_to(base / "missing_target")
            self._assert_file_equals(
                broken, "owner", match=False, label="broken_symlink"
            )

        other_target = make_file("symlink_other_target", b"other\n")
        other_link = base / "mismatch_symlink_other"
        other_link.symlink_to(other_target)
        with self.subTest(case="symlink_other"):
            self._assert_file_equals(
                other_link, "owner", match=False, label="symlink_other"
            )

        chmod_path = make_file("mismatch_chmod000", b"owner\n")
        chmod_path.chmod(0)
        try:
            if os.geteuid() != 0:
                with self.subTest(case="chmod000"):
                    self._assert_file_equals(
                        chmod_path, "owner", match=False, label="chmod000"
                    )
        finally:
            chmod_path.chmod(0o600)

    def _assert_lock_owner(
        self,
        kind: str,
        lock_dir: Path,
        owner_file: Path,
        owner: str,
        *,
        match: bool,
        label: str,
    ) -> None:
        if kind == "lock":
            functions = ("_say_file_content_equals", "_is_lock_owner")
            body = (
                'LOCK_DIR="$T_LOCK_DIR"\n'
                'LOCK_OWNER_FILE="$T_OWNER_FILE"\n'
                'MY_OWNER="$T_MY_OWNER"\n'
                "rc=0\n"
                "_is_lock_owner || rc=$?\n"
                'printf \'RC=%s\\n\' "$rc"\n'
            )
            env = {
                "T_LOCK_DIR": str(lock_dir),
                "T_OWNER_FILE": str(owner_file),
                "T_MY_OWNER": owner,
            }
        else:
            functions = (
                "_say_file_content_equals",
                "_is_voicevox_synth_lock_owner",
            )
            body = (
                'VOICEVOX_SYNTH_LOCK="$T_SYNTH_LOCK"\n'
                'VOICEVOX_SYNTH_OWNER_FILE="$T_OWNER_FILE"\n'
                'MY_OWNER="$T_MY_OWNER"\n'
                "rc=0\n"
                "_is_voicevox_synth_lock_owner || rc=$?\n"
                'printf \'RC=%s\\n\' "$rc"\n'
            )
            env = {
                "T_SYNTH_LOCK": str(lock_dir),
                "T_OWNER_FILE": str(owner_file),
                "T_MY_OWNER": owner,
            }
        result = self.run_shell(body, functions=functions, env_extra=env)
        self.assertEqual(result.returncode, 0, f"{label}: {result.stderr}")
        self.assertEqual(result.stderr, "", label)
        self.assertEqual(
            result.stdout.strip(),
            f"RC={0 if match else 1}",
            f"{label}: {result.stdout}",
        )
        self.assertEqual(self.log_lines("cat"), [], label)
        self.assertEqual(self.log_lines("date"), [], label)
        self.assertEqual(self.log_lines("ls"), [], label)

    def test_lock_owner_helpers_match_and_mismatch_without_cat_fork(self) -> None:
        owner = "owner:123"
        cases = (
            "match_lf",
            "match_no_lf",
            "match_multi_lf",
            "match_symlink",
            "mismatch_empty",
            "mismatch_absent",
            "mismatch_other",
            "mismatch_trailing_space",
            "mismatch_crlf",
            "mismatch_multiline",
            "mismatch_backslash",
            "mismatch_directory",
            "mismatch_chmod000",
            "mismatch_broken_symlink",
            "mismatch_symlink_other",
            "missing_lock_dir",
        )
        for kind in ("lock", "voicevox"):
            for case_name in cases:
                with self.subTest(kind=kind, case=case_name):
                    base = self.work / "owners" / f"{kind}-{case_name}"
                    base.mkdir(parents=True)
                    lock_dir = base / "lock"
                    lock_dir.mkdir()
                    owner_file = lock_dir / "owner_pid"
                    match = False
                    restore_mode = None
                    if case_name == "match_lf":
                        owner_file.write_bytes((owner + "\n").encode("utf-8"))
                        match = True
                    elif case_name == "match_no_lf":
                        owner_file.write_bytes(owner.encode("utf-8"))
                        match = True
                    elif case_name == "match_multi_lf":
                        owner_file.write_bytes(
                            (owner + "\n\n\n").encode("utf-8")
                        )
                        match = True
                    elif case_name == "match_symlink":
                        target = base / "owner_target"
                        target.write_bytes((owner + "\n").encode("utf-8"))
                        owner_file.symlink_to(target)
                        match = True
                    elif case_name == "mismatch_empty":
                        owner_file.write_bytes(b"")
                    elif case_name == "mismatch_absent":
                        pass
                    elif case_name == "mismatch_other":
                        owner_file.write_bytes(b"other:999\n")
                    elif case_name == "mismatch_trailing_space":
                        owner_file.write_bytes((owner + " \n").encode("utf-8"))
                    elif case_name == "mismatch_crlf":
                        owner_file.write_bytes((owner + "\r\n").encode("utf-8"))
                    elif case_name == "mismatch_multiline":
                        owner_file.write_bytes(
                            (owner + "\nother\n").encode("utf-8")
                        )
                    elif case_name == "mismatch_backslash":
                        owner_file.write_bytes((owner + "\\\n").encode("utf-8"))
                    elif case_name == "mismatch_directory":
                        owner_file.mkdir()
                    elif case_name == "mismatch_chmod000":
                        if os.geteuid() == 0:
                            continue
                        owner_file.write_bytes((owner + "\n").encode("utf-8"))
                        owner_file.chmod(0)
                        restore_mode = 0o600
                    elif case_name == "mismatch_broken_symlink":
                        owner_file.symlink_to(base / "missing_target")
                    elif case_name == "mismatch_symlink_other":
                        target = base / "other_target"
                        target.write_bytes(b"other\n")
                        owner_file.symlink_to(target)
                    elif case_name == "missing_lock_dir":
                        lock_dir = base / "missing_lock"
                        owner_file = base / "owner_outside_lock"
                        owner_file.write_bytes((owner + "\n").encode("utf-8"))
                    else:
                        raise AssertionError(case_name)
                    try:
                        self._assert_lock_owner(
                            kind,
                            lock_dir,
                            owner_file,
                            owner,
                            match=match,
                            label=f"{kind}-{case_name}",
                        )
                    finally:
                        if restore_mode is not None and owner_file.exists():
                            owner_file.chmod(restore_mode)

    # ------------------------------------------------------------------
    # 4. Lock heartbeat helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _heartbeat_body(kind: str) -> str:
        if kind == "lock":
            return (
                'LOCK_DIR="$T_LOCK_DIR"\n'
                'LOCK_OWNER_FILE="$T_OWNER_FILE"\n'
                'LOCK_HEARTBEAT_FILE="$T_HEARTBEAT_FILE"\n'
                'MY_OWNER="$T_MY_OWNER"\n'
                "_touch_lock_heartbeat\n"
                'printf \'DONE=1\\n\'\n'
            )
        return (
            'VOICEVOX_SYNTH_LOCK="$T_SYNTH_LOCK"\n'
            'VOICEVOX_SYNTH_OWNER_FILE="$T_OWNER_FILE"\n'
            'VOICEVOX_SYNTH_HEARTBEAT_FILE="$T_HEARTBEAT_FILE"\n'
            'MY_OWNER="$T_MY_OWNER"\n'
            "_touch_voicevox_synth_lock_heartbeat\n"
            'printf \'DONE=1\\n\'\n'
        )

    @staticmethod
    def _heartbeat_env(
        kind: str,
        lock_dir: Path,
        owner_file: Path,
        heartbeat_file: Path,
        owner: str,
    ) -> dict[str, str]:
        if kind == "lock":
            return {
                "T_LOCK_DIR": str(lock_dir),
                "T_OWNER_FILE": str(owner_file),
                "T_HEARTBEAT_FILE": str(heartbeat_file),
                "T_MY_OWNER": owner,
            }
        return {
            "T_SYNTH_LOCK": str(lock_dir),
            "T_OWNER_FILE": str(owner_file),
            "T_HEARTBEAT_FILE": str(heartbeat_file),
            "T_MY_OWNER": owner,
        }

    def test_heartbeat_helpers_update_owner_and_truncate_heartbeat_without_forks(
        self,
    ) -> None:
        owner = "owner:42"
        for kind in ("lock", "voicevox"):
            for existing_heartbeat in (True, False):
                with self.subTest(
                    kind=kind, existing_heartbeat=existing_heartbeat
                ):
                    base = (
                        self.work
                        / "heartbeats"
                        / f"{kind}-{int(existing_heartbeat)}"
                    )
                    base.mkdir(parents=True)
                    lock_dir = base / "lock"
                    lock_dir.mkdir()
                    owner_file = lock_dir / "owner_pid"
                    owner_file.write_bytes(owner.encode("utf-8"))
                    heartbeat_file = lock_dir / "heartbeat"
                    if existing_heartbeat:
                        heartbeat_file.write_bytes(
                            b"stale-heartbeat-content\n" * 8
                        )
                    result = self.run_shell(
                        self._heartbeat_body(kind),
                        functions=HEARTBEAT_FUNCTIONS,
                        env_extra=self._heartbeat_env(
                            kind, lock_dir, owner_file, heartbeat_file, owner
                        ),
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(result.stdout.strip(), "DONE=1")
                    expected_date_calls = 0 if self.modern_shell else 1
                    self.assertEqual(
                        len(self.log_lines("date")),
                        expected_date_calls,
                        self.log_lines("date"),
                    )
                    self.assertEqual(self.log_lines("cat"), [])
                    self.assertEqual(self.log_lines("ls"), [])
                    self.assertEqual(
                        owner_file.read_bytes(),
                        (owner + "\n").encode("utf-8"),
                    )
                    heartbeat_text = heartbeat_file.read_bytes().decode("utf-8")
                    self.assertRegex(heartbeat_text, r"^[0-9]+\n$")
                    self.assertLess(
                        abs(int(heartbeat_text.strip()) - int(time.time())), 30
                    )
                    self.assertLessEqual(
                        len(heartbeat_file.read_bytes()), 12
                    )

    def test_heartbeat_helpers_leave_files_unchanged_when_not_owner_or_absent(
        self,
    ) -> None:
        owner = "owner:42"
        scenarios = (
            "other_owner",
            "empty_owner",
            "absent_owner",
            "missing_lock_dir",
        )
        for kind in ("lock", "voicevox"):
            for scenario in scenarios:
                with self.subTest(kind=kind, scenario=scenario):
                    base = self.work / "heartbeat-noop" / f"{kind}-{scenario}"
                    base.mkdir(parents=True)
                    lock_dir = base / "lock"
                    lock_dir.mkdir()
                    owner_file = lock_dir / "owner_pid"
                    heartbeat_file = lock_dir / "heartbeat"
                    heartbeat_before = b"555\n"
                    heartbeat_file.write_bytes(heartbeat_before)
                    owner_before: bytes | None = None
                    if scenario == "other_owner":
                        owner_before = b"other:999\n"
                        owner_file.write_bytes(owner_before)
                    elif scenario == "empty_owner":
                        owner_before = b""
                        owner_file.write_bytes(b"")
                    elif scenario == "absent_owner":
                        pass
                    elif scenario == "missing_lock_dir":
                        lock_dir = base / "missing_lock"
                        owner_file = base / "owner_outside_lock"
                        owner_before = (owner + "\n").encode("utf-8")
                        owner_file.write_bytes(owner_before)
                    result = self.run_shell(
                        self._heartbeat_body(kind),
                        functions=HEARTBEAT_FUNCTIONS,
                        env_extra=self._heartbeat_env(
                            kind, lock_dir, owner_file, heartbeat_file, owner
                        ),
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, "")
                    self.assertEqual(result.stdout.strip(), "DONE=1")
                    self.assertEqual(self.log_lines("cat"), [])
                    self.assertEqual(self.log_lines("ls"), [])
                    self.assertEqual(self.log_lines("date"), [])
                    self.assertEqual(heartbeat_file.read_bytes(), heartbeat_before)
                    if owner_before is None:
                        self.assertFalse(owner_file.exists())
                    else:
                        self.assertEqual(owner_file.read_bytes(), owner_before)

    # ------------------------------------------------------------------
    # 5. _wait_for_player_pid
    # ------------------------------------------------------------------

    def _setup_wait_dirs(
        self, base: Path, owner: str
    ) -> tuple[dict[str, str], Path, Path, Path]:
        lock_dir = base / "lock"
        lock_dir.mkdir()
        owner_file = lock_dir / "owner_pid"
        owner_file.write_bytes((owner + "\n").encode("utf-8"))
        heartbeat_file = lock_dir / "heartbeat"
        heartbeat_file.write_bytes(b"0\n")
        synth_dir = base / "synth"
        synth_dir.mkdir()
        synth_owner = synth_dir / "owner_pid"
        synth_owner.write_bytes((owner + "\n").encode("utf-8"))
        synth_heartbeat = synth_dir / "heartbeat"
        synth_heartbeat.write_bytes(b"0\n")
        env = {
            "T_LOCK_DIR": str(lock_dir),
            "T_OWNER_FILE": str(owner_file),
            "T_HEARTBEAT_FILE": str(heartbeat_file),
            "T_SYNTH_LOCK": str(synth_dir),
            "T_SYNTH_OWNER_FILE": str(synth_owner),
            "T_SYNTH_HEARTBEAT_FILE": str(synth_heartbeat),
            "T_MY_OWNER": owner,
            "T_LOG": str(base / "log.txt"),
        }
        return env, heartbeat_file, synth_heartbeat

    @unittest.skipUnless(
        MODERN_BASH, "requires bash >= 4.2 for date-free wait loop"
    )
    def test_wait_for_player_pid_uses_epoch_helpers_without_forks(self) -> None:
        owner = "owner:77"
        base = self.work / "wait"
        base.mkdir()
        env, heartbeat_file, synth_heartbeat = self._setup_wait_dirs(
            base, owner
        )
        body = (
            "PLAYER_WAIT_RC=0\n"
            "PLAYER_WAIT_ELAPSED=0\n"
            "PLAYER_WAIT_TIMED_OUT=0\n"
            "SAY_TRUNCATE_GRACE_SEC=1\n"
            "SAY_HANG_EXTRA_SEC=1\n"
            'LOCK_DIR="$T_LOCK_DIR"\n'
            'LOCK_OWNER_FILE="$T_OWNER_FILE"\n'
            'LOCK_HEARTBEAT_FILE="$T_HEARTBEAT_FILE"\n'
            'VOICEVOX_SYNTH_LOCK="$T_SYNTH_LOCK"\n'
            'VOICEVOX_SYNTH_OWNER_FILE="$T_SYNTH_OWNER_FILE"\n'
            'VOICEVOX_SYNTH_HEARTBEAT_FILE="$T_SYNTH_HEARTBEAT_FILE"\n'
            'MY_OWNER="$T_MY_OWNER"\n'
            "_KILL0_CALLS=0\n"
            "_KILL_OTHER_CALLS=0\n"
            "kill() {\n"
            '  if [ "${1:-}" = "-0" ]; then\n'
            "    _KILL0_CALLS=$((_KILL0_CALLS + 1))\n"
            '    if [ "$_KILL0_CALLS" -le 1 ]; then\n'
            "      return 0\n"
            "    fi\n"
            "    return 1\n"
            "  fi\n"
            "  _KILL_OTHER_CALLS=$((_KILL_OTHER_CALLS + 1))\n"
            "  return 0\n"
            "}\n"
            "docich_poll_sleep() { :; }\n"
            '_log() { printf \'%s\\n\' "$*" >> "$T_LOG"; }\n'
            "( exit 0 ) &\n"
            "player_pid=$!\n"
            "rc=0\n"
            '_wait_for_player_pid "$player_pid" 1 1 || rc=$?\n'
            'printf \'FUNC_RC=%s\\n\' "$rc"\n'
            'printf \'WAIT_RC=%s\\n\' "$PLAYER_WAIT_RC"\n'
            'printf \'ELAPSED=%s\\n\' "$PLAYER_WAIT_ELAPSED"\n'
            'printf \'TIMED_OUT=%s\\n\' "$PLAYER_WAIT_TIMED_OUT"\n'
            'printf \'KILL0=%s\\n\' "$_KILL0_CALLS"\n'
            'printf \'KILL_OTHER=%s\\n\' "$_KILL_OTHER_CALLS"\n'
        )
        result = self.run_shell(body, functions=WAIT_FUNCTIONS, env_extra=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        values = self.parse_kv(result.stdout)
        self.assertEqual(values.get("FUNC_RC"), "0", result.stdout)
        self.assertEqual(values.get("WAIT_RC"), "0", result.stdout)
        self.assertRegex(values.get("ELAPSED", ""), r"^[0-9]+$")
        self.assertLessEqual(int(values["ELAPSED"]), 5)
        self.assertEqual(values.get("TIMED_OUT"), "0")
        self.assertGreaterEqual(int(values.get("KILL0", "0")), 2)
        self.assertEqual(values.get("KILL_OTHER"), "0")
        self.assert_no_script_forks(result)
        log_file = base / "log.txt"
        self.assertFalse(
            log_file.exists() and log_file.read_text(encoding="utf-8")
        )
        for heartbeat in (heartbeat_file, synth_heartbeat):
            self.assertRegex(
                heartbeat.read_bytes().decode("utf-8"), r"^[0-9]+\n$"
            )

    def test_wait_for_player_pid_epoch_calls_cover_start_loop_and_end(
        self,
    ) -> None:
        base = self.work / "wait-fallback"
        base.mkdir()
        body = (
            PRINTF_WITHOUT_TIME_FORMAT_STUB
            + "PLAYER_WAIT_RC=0\n"
            + "PLAYER_WAIT_ELAPSED=0\n"
            + "PLAYER_WAIT_TIMED_OUT=0\n"
            + "SAY_TRUNCATE_GRACE_SEC=1\n"
            + "SAY_HANG_EXTRA_SEC=1\n"
            + "_touch_lock_heartbeat() { :; }\n"
            + "_touch_voicevox_synth_lock_heartbeat() { :; }\n"
            + "_KILL0_CALLS=0\n"
            + "kill() {\n"
            + '  if [ "${1:-}" = "-0" ]; then\n'
            + "    _KILL0_CALLS=$((_KILL0_CALLS + 1))\n"
            + '    if [ "$_KILL0_CALLS" -le 1 ]; then return 0; fi\n'
            + "    return 1\n"
            + "  fi\n"
            + "  return 0\n"
            + "}\n"
            + "docich_poll_sleep() { :; }\n"
            + "_log() { :; }\n"
            + "( exit 0 ) &\n"
            + "player_pid=$!\n"
            + "rc=0\n"
            + '_wait_for_player_pid "$player_pid" 1 0 || rc=$?\n'
            + 'printf \'FUNC_RC=%s\\n\' "$rc"\n'
            + 'printf \'ELAPSED=%s\\n\' "$PLAYER_WAIT_ELAPSED"\n'
        )
        result = self.run_shell(body, functions=WAIT_FUNCTIONS)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        values = self.parse_kv(result.stdout)
        self.assertEqual(values.get("FUNC_RC"), "0", result.stdout)
        self.assertRegex(values.get("ELAPSED", ""), r"^[0-9]+$")
        self.assertEqual(self.log_lines("date"), ["+%s", "+%s", "+%s"])
        self.assertEqual(self.log_lines("cat"), [])
        self.assertEqual(self.log_lines("ls"), [])

    # ------------------------------------------------------------------
    # 6. Comment queue / backlog checks
    # ------------------------------------------------------------------

    @staticmethod
    def _make_default_queue(cwd: Path) -> Path:
        queue = cwd / "tmp" / ".comment_queue"
        queue.mkdir(parents=True, exist_ok=True)
        return queue

    def _run_queue(
        self,
        *,
        cwd: Path,
        env_extra: dict[str, str] | None = None,
        failglob: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        prefix = "shopt -s failglob\n" if failglob else ""
        body = (
            prefix
            + "rc_pending=0\n"
            + "_has_pending_comment_queue || rc_pending=$?\n"
            + "rc_backlog=0\n"
            + "_comment_backlog_pending || rc_backlog=$?\n"
            + 'printf \'PENDING=%s\\n\' "$rc_pending"\n'
            + 'printf \'BACKLOG=%s\\n\' "$rc_backlog"\n'
            + "if shopt -q failglob; then printf 'FAILGLOB=on\\n'; "
            + "else printf 'FAILGLOB=off\\n'; fi\n"
        )
        return self.run_shell(
            body,
            functions=QUEUE_FUNCTIONS,
            cwd=cwd,
            env_extra=env_extra,
        )

    def _assert_queue_result(
        self,
        result: subprocess.CompletedProcess[str],
        *,
        pending: int,
        backlog: int,
        failglob: bool,
        label: str,
    ) -> None:
        self.assertEqual(result.returncode, 0, f"{label}: {result.stderr}")
        self.assertEqual(result.stderr, "", label)
        values = self.parse_kv(result.stdout)
        self.assertEqual(
            values.get("PENDING"), str(pending), f"{label}: {result.stdout}"
        )
        self.assertEqual(
            values.get("BACKLOG"), str(backlog), f"{label}: {result.stdout}"
        )
        self.assertEqual(
            values.get("FAILGLOB"),
            "on" if failglob else "off",
            f"{label}: {result.stdout}",
        )
        self.assertEqual(self.log_lines("ls"), [], label)
        self.assertEqual(self.log_lines("cat"), [], label)
        self.assertEqual(self.log_lines("date"), [], label)

    def _queue_case(
        self,
        label: str,
        setup,
        *,
        pending: int,
        backlog: int,
        env: dict[str, str] | None = None,
        failglob: bool = False,
        cwd_name: str | None = None,
    ) -> None:
        with self.subTest(case=label):
            cwd = self.work / "queue-cases" / (cwd_name or label)
            cwd.mkdir(parents=True, exist_ok=True)
            extra = dict(env or {})
            if setup is not None:
                setup(cwd, extra)
            result = self._run_queue(
                cwd=cwd, env_extra=extra, failglob=failglob
            )
            self._assert_queue_result(
                result,
                pending=pending,
                backlog=backlog,
                failglob=failglob,
                label=label,
            )

    def test_comment_queue_helpers_detect_txt_playing_dirs_links_and_hidden_files(
        self,
    ) -> None:
        def write_in_queue(name: str, data: bytes = b"x\n"):
            def setup(cwd: Path, extra: dict[str, str]) -> None:
                (self._make_default_queue(cwd) / name).write_bytes(data)

            return setup

        def mkdir_in_queue(name: str):
            def setup(cwd: Path, extra: dict[str, str]) -> None:
                (self._make_default_queue(cwd) / name).mkdir(
                    parents=True, exist_ok=True
                )

            return setup

        def add_symlink(
            name: str, target_rel: str, *, broken: bool = False
        ):
            def setup(cwd: Path, extra: dict[str, str]) -> None:
                queue = self._make_default_queue(cwd)
                target = cwd / target_rel
                if not broken:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"target\n")
                (queue / name).symlink_to(target)

            return setup

        self._queue_case(
            "empty_absent", None, pending=1, backlog=1
        )
        self._queue_case(
            "empty_dir",
            lambda cwd, extra: self._make_default_queue(cwd),
            pending=1,
            backlog=1,
        )
        self._queue_case(
            "txt_file",
            write_in_queue("comment_1.txt"),
            pending=0,
            backlog=0,
        )
        self._queue_case(
            "playing_file",
            write_in_queue("comment_1.playing"),
            pending=1,
            backlog=0,
        )
        self._queue_case(
            "txt_directory",
            mkdir_in_queue("comment_dir.txt"),
            pending=0,
            backlog=0,
        )
        self._queue_case(
            "playing_directory",
            mkdir_in_queue("comment_dir.playing"),
            pending=1,
            backlog=0,
        )
        self._queue_case(
            "txt_symlink",
            add_symlink("comment_link.txt", "targets/real.txt"),
            pending=0,
            backlog=0,
        )
        self._queue_case(
            "playing_symlink",
            add_symlink("comment_link.playing", "targets/real.playing"),
            pending=1,
            backlog=0,
        )
        self._queue_case(
            "txt_broken_symlink",
            add_symlink(
                "comment_broken.txt", "targets/missing.txt", broken=True
            ),
            pending=0,
            backlog=0,
        )
        self._queue_case(
            "playing_broken_symlink",
            add_symlink(
                "comment_broken.playing",
                "targets/missing.playing",
                broken=True,
            ),
            pending=1,
            backlog=0,
        )

        def hidden_only(cwd: Path, extra: dict[str, str]) -> None:
            queue = self._make_default_queue(cwd)
            for name in (
                ".comment_hidden.txt",
                ".comment_hidden.playing",
                ".DS_Store",
                "notes.txt",
                "comment_noext",
            ):
                (queue / name).write_bytes(b"x\n")

        self._queue_case(
            "hidden_only_ignored", hidden_only, pending=1, backlog=1
        )

    def test_comment_queue_helpers_respect_comment_queue_dir_and_quoted_paths(
        self,
    ) -> None:
        def default_file(cwd: Path, extra: dict[str, str]) -> None:
            (self._make_default_queue(cwd) / "comment_default.txt").write_bytes(
                b"x\n"
            )

        custom_empty = self.work / "queue-custom-empty"
        custom_empty.mkdir()
        self._queue_case(
            "custom_empty_ignores_default",
            default_file,
            pending=0,
            backlog=1,
            env={"COMMENT_QUEUE_DIR": str(custom_empty)},
        )

        custom_with = self.work / "queue-custom-with"
        custom_with.mkdir()
        (custom_with / "comment_custom.txt").write_bytes(b"x\n")
        self._queue_case(
            "custom_txt_visible_only_to_backlog",
            None,
            pending=1,
            backlog=0,
            env={"COMMENT_QUEUE_DIR": str(custom_with)},
        )

        custom_playing = self.work / "queue-custom-playing"
        custom_playing.mkdir()
        (custom_playing / "comment_custom.playing").write_bytes(b"x\n")
        self._queue_case(
            "custom_playing_visible_only_to_backlog",
            None,
            pending=1,
            backlog=0,
            env={"COMMENT_QUEUE_DIR": str(custom_playing)},
        )

        self._queue_case(
            "empty_env_uses_default",
            default_file,
            pending=0,
            backlog=0,
            env={"COMMENT_QUEUE_DIR": ""},
        )

        def spaced_cwd_file(cwd: Path, extra: dict[str, str]) -> None:
            queue = self._make_default_queue(cwd)
            (queue / "comment_[1] a b.txt").write_bytes(b"x\n")

        self._queue_case(
            "spaced_bracket_cwd",
            spaced_cwd_file,
            pending=0,
            backlog=0,
            cwd_name="cwd dir [1]",
        )

        bracket_dir = self.work / "queue dir [1]"
        bracket_dir.mkdir()
        (bracket_dir / "comment_x.playing").write_bytes(b"x\n")
        self._queue_case(
            "spaced_bracket_custom_dir",
            None,
            pending=1,
            backlog=0,
            env={"COMMENT_QUEUE_DIR": str(bracket_dir)},
        )

        decoy = self.work / "missing 1 dir"
        decoy.mkdir()
        (decoy / "comment_decoy.txt").write_bytes(b"x\n")
        missing_bracket = self.work / "missing [1] dir"
        self._queue_case(
            "bracket_dir_literal_not_glob",
            None,
            pending=1,
            backlog=1,
            env={"COMMENT_QUEUE_DIR": str(missing_bracket)},
        )

    def test_comment_queue_helpers_preserve_failglob_without_aborting(self) -> None:
        self._queue_case(
            "failglob_empty_absent",
            None,
            pending=0,
            backlog=0,
            failglob=True,
        )
        self._queue_case(
            "failglob_empty_dir",
            lambda cwd, extra: self._make_default_queue(cwd),
            pending=0,
            backlog=0,
            failglob=True,
        )

        def with_txt(cwd: Path, extra: dict[str, str]) -> None:
            (self._make_default_queue(cwd) / "comment_1.txt").write_bytes(
                b"x\n"
            )

        self._queue_case(
            "failglob_txt",
            with_txt,
            pending=0,
            backlog=0,
            failglob=True,
        )

    # ------------------------------------------------------------------
    # 7. Static checks
    # ------------------------------------------------------------------

    def test_static_checks_old_forks_removed_and_no_shopt_toggle_added(
        self,
    ) -> None:
        functions = {
            name: extract_shell_function(name) for name in TARGET_FUNCTIONS
        }

        for name, source in functions.items():
            with self.subTest(function=name):
                self.assertNotRegex(source, r"\$\(cat\b")
                self.assertNotRegex(source, r"\bls\b[^\n]*comment_\*")
                self.assertNotRegex(source, r"\bshopt\s+-[su]\b")

        for name in CHANGED_FUNCTIONS:
            with self.subTest(function=name):
                self.assertNotIn("$(date +%s)", functions[name])
                self.assertNotRegex(functions[name], r"\bdate\s+\+%s\b")

        self.assertNotIn("$(date +%s)", functions["_say_now_epoch"])
        self.assertNotIn("$(date +%s)", functions["_say_file_content_equals"])

        epoch_into = functions["_say_now_epoch_into"]
        self.assertEqual(epoch_into.count("$(date +%s)"), 1)
        self.assertIn("__say_epoch_val=$(date +%s) || return $?", epoch_into)
        self.assertIn(
            "printf -v __say_epoch_val '%(%s)T' -1 2>/dev/null", epoch_into
        )

        file_equals = functions["_say_file_content_equals"]
        self.assertIn('2>/dev/null <"$_file" || true', file_equals)
        self.assertIn(
            'while IFS= read -r _line || [ -n "$_line" ]; do', file_equals
        )

        wait_source = functions["_wait_for_player_pid"]
        self.assertEqual(
            wait_source.count("_say_now_epoch_into"), 3, wait_source
        )
        for name in (
            "_touch_lock_heartbeat",
            "_touch_voicevox_synth_lock_heartbeat",
        ):
            self.assertIn("_say_now_epoch >", functions[name])
        self.assertIn(
            '_say_file_content_equals "$LOCK_OWNER_FILE" "$MY_OWNER"',
            functions["_is_lock_owner"],
        )
        self.assertIn(
            '_say_file_content_equals "$VOICEVOX_SYNTH_OWNER_FILE" "$MY_OWNER"',
            functions["_is_voicevox_synth_lock_owner"],
        )

        block_start, _ = _function_span("_say_now_epoch_into")
        _, block_end = _function_span("_comment_backlog_pending")
        block = "".join(SCRIPT_LINES[block_start : block_end + 1])
        self.assertNotRegex(block, r"\bshopt\s+-[su]\b")
        self.assertEqual(block.count("shopt -q failglob"), 2)


if __name__ == "__main__":
    sys.exit(unittest.main())
