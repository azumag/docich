"""Fail-closed Docker/gVisor execution with bounded pipes and mandatory cleanup.

The operator owns Docker and its runsc registration; candidates cannot configure
either. No mounts, generated images, host environment, or fallback executors.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import selectors
import subprocess
import time
import uuid

from .contract import Artifact, IMAGE_RE, MAX_INPUT, MAX_OUTPUT, StrategyError, decode, encode, validate_decision

_DIAGNOSTIC_PREFIX = b"docich-strategy-diagnostic:"
_DIAGNOSTIC_CODES = frozenset({
    "strategy_source_compile_failed",
    "strategy_source_exec_failed",
    "strategy_missing_decide",
    "strategy_decide_exception",
    "strategy_memory_error",
    "strategy_result_unserializable",
    "strategy_result_output_limit",
    "strategy_exit_called",
})
_DIAGNOSTIC_EXCEPTIONS = frozenset({
    "ArithmeticError", "AssertionError", "AttributeError", "BaseException",
    "BaseExceptionGroup", "BlockingIOError", "BrokenPipeError", "BufferError",
    "BytesWarning", "ChildProcessError", "ConnectionAbortedError", "ConnectionError",
    "ConnectionRefusedError", "ConnectionResetError", "DeprecationWarning", "EOFError",
    "EncodingWarning", "EnvironmentError", "Exception", "ExceptionGroup",
    "FileExistsError", "FileNotFoundError", "FloatingPointError", "FutureWarning",
    "GeneratorExit", "IOError", "ImportError", "ImportWarning",
    "IndentationError", "IndexError", "InterruptedError", "IsADirectoryError",
    "KeyError", "KeyboardInterrupt", "LookupError", "MemoryError",
    "ModuleNotFoundError", "NameError", "NotADirectoryError", "NotImplementedError",
    "OSError", "OverflowError", "PendingDeprecationWarning", "PermissionError",
    "ProcessLookupError", "RecursionError", "ReferenceError", "ResourceWarning",
    "RuntimeError", "RuntimeWarning", "StopAsyncIteration", "StopIteration",
    "SyntaxError", "SyntaxWarning", "SystemError", "SystemExit",
    "TabError", "TimeoutError", "TypeError", "UnboundLocalError",
    "UnicodeDecodeError", "UnicodeEncodeError", "UnicodeError", "UnicodeTranslateError",
    "UnicodeWarning", "UserWarning", "ValueError", "Warning",
    "ZeroDivisionError", "decimal.DivisionByZero", "decimal.InvalidContext", "decimal.InvalidOperation",
    "json.decoder.JSONDecodeError", "re.error", "statistics.StatisticsError",
})
_PRIMARY_INFERRED_CODES = frozenset({
    "strategy_memory_limit",
    "strategy_process_exited",
    "strategy_stderr_exit",
    "strategy_result_export_failed",
})
_PRECISE_VALIDATION_PREFIXES = ("invalid_", "nonfinite_", "json_", "duplicate_")

_DIAGNOSTIC_HARNESS_HEAD = '''import json as _json
import os as _os

_OUTPUT_LIMIT = 64 * 1024
_PREFIX = "docich-strategy-diagnostic:"
_EXCEPTION_NAMES = frozenset(__EXCEPTION_NAMES__)
_CANDIDATE_SOURCE = '''

_DIAGNOSTIC_HARNESS_TAIL = '''


def _exception_name(_error):
    _module = type(_error).__module__
    _name = type(_error).__name__
    if _module == "builtins" and _name in _EXCEPTION_NAMES:
        return _name
    _qualified = _module + "." + _name
    if _qualified in _EXCEPTION_NAMES:
        return _qualified
    return ""


def _strategy_line(_error):
    _line = 0
    _syntax_line = getattr(_error, "lineno", None)
    if type(_syntax_line) is int and 0 < _syntax_line < 1000000:
        _line = _syntax_line
    _trace = getattr(_error, "__traceback__", None)
    while _trace is not None:
        if getattr(_trace.tb_frame.f_code, "co_filename", "") == "/candidate.py":
            if 0 < _trace.tb_lineno < 1000000:
                _line = _trace.tb_lineno
        _trace = _trace.tb_next
    return _line


def _diagnostic_exit(_code, _error=None):
    _name = "" if _error is None else _exception_name(_error)
    _line = 0 if _error is None else _strategy_line(_error)
    _suffix = ""
    if _name or _line:
        _suffix = ":" + _name
        if _line:
            _suffix += ":" + str(_line)
    try:
        _os.write(2, ("\\n" + _PREFIX + _code + _suffix + "\\n").encode("ascii"))
    except BaseException:
        pass
    raise SystemExit(1)


def decide(context):
    _scope = {"__name__": "strategy", "__file__": "/strategy.py"}
    try:
        _code_object = compile(_CANDIDATE_SOURCE, "/candidate.py", "exec")
    except MemoryError as _error:
        _diagnostic_exit("strategy_memory_error", _error)
    except BaseException as _error:
        _diagnostic_exit("strategy_source_compile_failed", _error)
    try:
        exec(_code_object, _scope)
    except MemoryError as _error:
        _diagnostic_exit("strategy_memory_error", _error)
    except SystemExit as _error:
        _diagnostic_exit("strategy_exit_called", _error)
    except BaseException as _error:
        _diagnostic_exit("strategy_source_exec_failed", _error)
    _candidate_decide = _scope.get("decide")
    if not callable(_candidate_decide):
        _diagnostic_exit("strategy_missing_decide")
    try:
        _result = _candidate_decide(context)
    except MemoryError as _error:
        _diagnostic_exit("strategy_memory_error", _error)
    except SystemExit as _error:
        _diagnostic_exit("strategy_exit_called", _error)
    except BaseException as _error:
        _diagnostic_exit("strategy_decide_exception", _error)
    try:
        _encoded = _json.dumps(
            _result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
    except MemoryError as _error:
        _diagnostic_exit("strategy_memory_error", _error)
    except BaseException as _error:
        _diagnostic_exit("strategy_result_unserializable", _error)
    if len(_encoded) > _OUTPUT_LIMIT:
        _diagnostic_exit("strategy_result_output_limit")
    return _result
'''


_DETAIL_KEYS = (
    "container_nonzero", "container_timeout", "container_inspected", "exit_code", "oom_killed",
    "stderr_shape", "stderr_bytes", "stdout_bytes", "guest_diagnostic",
    "guest_exception", "guest_line", "container_status",
)


def diagnostic_source(source: str) -> str:
    """Wrap a candidate in the fixed forensic harness sent to the unchanged guest image."""
    exceptions = repr(sorted(_DIAGNOSTIC_EXCEPTIONS))
    head = _DIAGNOSTIC_HARNESS_HEAD.replace("__EXCEPTION_NAMES__", exceptions, 1)
    return head + repr(source) + _DIAGNOSTIC_HARNESS_TAIL


def _guest_diagnostic(stderr: bytes) -> dict | None:
    for line in stderr.splitlines():
        if not line.startswith(_DIAGNOSTIC_PREFIX):
            continue
        try:
            text = line[len(_DIAGNOSTIC_PREFIX):].strip().decode("ascii")
        except UnicodeDecodeError:
            continue
        parts = text.split(":")
        code = parts[0]
        if code not in _DIAGNOSTIC_CODES or len(parts) > 3:
            continue
        exception = parts[1] if len(parts) > 1 and parts[1] in _DIAGNOSTIC_EXCEPTIONS else None
        guest_line = None
        if len(parts) > 2 and parts[2].isdigit():
            number = int(parts[2])
            if 0 < number < 1000000:
                guest_line = number
        return {"code": code, "exception": exception, "line": guest_line}
    return None


def _stderr_diagnostics(stderr: bytes, stdout_bytes: int) -> dict:
    guest = _guest_diagnostic(stderr)
    if guest is not None:
        shape = "protocol"
    elif not stderr:
        shape = "empty"
    elif stderr.strip() == b"strategy_failed":
        shape = "legacy"
    else:
        shape = "foreign"
    return {
        "container_nonzero": True,
        "guest_diagnostic": None if guest is None else guest["code"],
        "guest_exception": None if guest is None else guest["exception"],
        "guest_line": None if guest is None else guest["line"],
        "stderr_shape": shape,
        "stderr_bytes": len(stderr),
        "stdout_bytes": stdout_bytes,
    }


def _primary_execution_code(diagnostics: dict, *, forensic: bool = False) -> str:
    if diagnostics.get("container_status") == "created":
        return "sandbox_container_start_failed"
    if diagnostics.get("oom_killed") is True or diagnostics.get("exit_code") == 137:
        return "strategy_memory_limit"
    guest = diagnostics.get("guest_diagnostic")
    if guest in _DIAGNOSTIC_CODES:
        return guest
    shape = diagnostics.get("stderr_shape")
    if shape == "empty":
        return "strategy_process_exited"
    if shape == "foreign":
        return "strategy_stderr_exit"
    if shape == "legacy":
        return "strategy_result_export_failed" if forensic else "strategy_execution_failed"
    return "strategy_execution_failed"


def _failure_snapshot(error: StrategyError) -> dict:
    snapshot = {"code": str(error)}
    diagnostics = getattr(error, "diagnostics", {})
    if isinstance(diagnostics, dict):
        for key in _DETAIL_KEYS:
            if key in diagnostics:
                snapshot[key] = diagnostics[key]
    return snapshot


def _final_execution_code(forensic: dict) -> str:
    if forensic.get("outcome") == "accepted":
        return "strategy_execution_not_reproduced"
    code = forensic.get("code")
    if code in _DIAGNOSTIC_CODES or code in _PRIMARY_INFERRED_CODES:
        return code
    if isinstance(code, str) and code.startswith(_PRECISE_VALIDATION_PREFIXES):
        return code
    return "strategy_execution_unclassified"


class SandboxError(StrategyError):
    def __init__(self, code: str, *, diagnostics: dict | None = None):
        super().__init__(code)
        self.diagnostics = dict(diagnostics or {})


class DockerSandbox:
    def __init__(self, image: str, *, state_dir: Path, docker: str = "docker", wall_seconds: float = 5):
        if not isinstance(image, str) or not IMAGE_RE.fullmatch(image):
            raise SandboxError("immutable_image_required")
        if not 0 < wall_seconds <= 10:
            raise SandboxError("invalid_time_limit")
        self.image, self.docker = image, docker
        self.state_dir = Path(state_dir)
        self.wall_seconds = wall_seconds

    def _command(self, *args: str, timeout: float = 10) -> bytes:
        try:
            result = subprocess.run([self.docker, *args], capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError("sandbox_control_unavailable") from exc
        if result.returncode:
            raise SandboxError("sandbox_control_failed")
        if len(result.stdout) > MAX_INPUT:
            raise SandboxError("sandbox_control_output_limit")
        return result.stdout

    def preflight(self) -> dict:
        # Ask Docker for only the reviewed capability fields. `{{json .}}` uses
        # Docker CLI's JSON serialization names, which are not the same keys as
        # the Go-template fields (`.MemoryLimit`, `.PidsLimit`, ...), causing a
        # false fail-closed result even when those capabilities are enabled.
        info_format = (
            '{"OSType":{{json .OSType}},"Runtimes":{{json .Runtimes}},'
            '"MemoryLimit":{{json .MemoryLimit}},"PidsLimit":{{json .PidsLimit}},'
            '"CPUCfsQuota":{{json .CPUCfsQuota}}}'
        )
        info = decode(self._command("info", "--format", info_format), limit=MAX_INPUT)
        if not isinstance(info, dict) or info.get("OSType") != "linux" or "runsc" not in info.get("Runtimes", {}):
            raise SandboxError("gvisor_required")
        if not info.get("MemoryLimit") or not info.get("PidsLimit") or not info.get("CPUCfsQuota"):
            raise SandboxError("resource_limits_unavailable")
        images = decode(self._command("image", "inspect", self.image), limit=MAX_INPUT)
        if not isinstance(images, list) or len(images) != 1:
            raise SandboxError("runtime_image_unavailable")
        config = images[0].get("Config", {})
        if config.get("Volumes") or config.get("Labels", {}).get("org.docich.paper-strategy.abi") != "1":
            raise SandboxError("runtime_image_invalid")
        return {"runtime": "runsc", "image": self.image, "abi": 1}

    @contextmanager
    def _singleflight(self):
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock = (self.state_dir / "sandbox.lock").open("a+")
        except OSError as exc:
            raise SandboxError("sandbox_lock_unavailable") from exc
        # Never replace or unlink this inode: all processes share one execution slot.
        with lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SandboxError("sandbox_busy") from exc
            except OSError as exc:
                raise SandboxError("sandbox_lock_unavailable") from exc
            yield

    def _create_args(self, name: str) -> list[str]:
        return ["create", "--name", name, "--label", "org.docich.paper-sandbox=1",
                "--runtime", "runsc", "--network", "none", "--read-only",
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                "--user", "65532:65532", "--cpus", "1", "--memory", "512m",
                "--memory-swap", "512m", "--pids-limit", "32", "--ipc", "none",
                "--ulimit", "nofile=64:64", "--ulimit", "core=0:0",
                "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=67108864,mode=1777",
                "--log-driver", "none", "--restart", "no", "--workdir", "/tmp",
                "--entrypoint", "/usr/local/bin/python", "--interactive", self.image,
                "-I", "-B", "/opt/docich/guest.py"]

    def _attach(self, name: str, payload: bytes) -> bytes:
        try:
            proc = subprocess.Popen([self.docker, "start", "--attach", "--interactive", name],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as exc:
            raise SandboxError("sandbox_start_failed") from exc
        output, errors = bytearray(), bytearray()
        remaining = memoryview(payload)
        deadline = time.monotonic() + self.wall_seconds
        try:
            with selectors.DefaultSelector() as selector:
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_WRITE if stream is proc.stdin else selectors.EVENT_READ)
                while selector.get_map():
                    left = deadline - time.monotonic()
                    if left <= 0:
                        diagnostics = _stderr_diagnostics(bytes(errors), len(output))
                        diagnostics.pop("container_nonzero", None)
                        diagnostics["container_timeout"] = True
                        raise SandboxError("sandbox_timeout", diagnostics=diagnostics)
                    for key, _ in selector.select(min(left, 0.1)):
                        stream = key.fileobj
                        if stream is proc.stdin:
                            try:
                                count = os.write(stream.fileno(), remaining[:8192])
                                remaining = remaining[count:]
                            except BrokenPipeError:
                                remaining = remaining[:0]
                            if not remaining:
                                selector.unregister(stream)
                                stream.close()
                        else:
                            chunk = os.read(stream.fileno(), 8192)
                            if not chunk:
                                selector.unregister(stream)
                                continue
                            buffer = output if stream is proc.stdout else errors
                            buffer.extend(chunk)
                            if len(buffer) > MAX_OUTPUT:
                                raise SandboxError("sandbox_output_limit")
                try:
                    code = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
                except subprocess.TimeoutExpired as exc:
                    diagnostics = _stderr_diagnostics(bytes(errors), len(output))
                    diagnostics.pop("container_nonzero", None)
                    diagnostics["container_timeout"] = True
                    raise SandboxError("sandbox_timeout", diagnostics=diagnostics) from exc
                if code != 0:
                    diagnostics = _stderr_diagnostics(bytes(errors), len(output))
                    raise SandboxError("strategy_execution_failed", diagnostics=diagnostics)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()
        return bytes(output)

    def _inspect_state(self, name: str) -> dict:
        unavailable = {"container_inspected": False, "exit_code": None, "oom_killed": None, "container_status": None}
        try:
            data = decode(self._command("container", "inspect", name), limit=MAX_INPUT)
        except StrategyError:
            return unavailable
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            return unavailable
        state = data[0].get("State")
        if not isinstance(state, dict):
            return unavailable
        exit_code = state.get("ExitCode")
        oom_killed = state.get("OOMKilled")
        status = state.get("Status")
        if status not in {"created", "running", "paused", "restarting", "removing", "exited", "dead"}:
            status = None
        return {
            "container_inspected": True,
            "exit_code": exit_code if type(exit_code) is int and 0 <= exit_code < 10000 else None,
            "oom_killed": oom_killed if type(oom_killed) is bool else None,
            "container_status": status,
        }

    def _cleanup_orphan(self) -> bool:
        # Kill/reap only this runner's orphan after host crash before doing more work.
        orphan_file = self.state_dir / "sandbox.active"
        try:
            if not orphan_file.exists():
                return False
            orphan = orphan_file.read_text().strip()
        except UnicodeError as exc:
            raise SandboxError("invalid_cleanup_receipt") from exc
        except OSError as exc:
            raise SandboxError("sandbox_cleanup_unavailable") from exc
        if not re.fullmatch(r"docich-paper-[0-9a-f]{32}", orphan):
            raise SandboxError("invalid_cleanup_receipt")
        self._remove(orphan)
        try:
            orphan_file.unlink()
        except OSError as exc:
            raise SandboxError("sandbox_cleanup_unavailable") from exc
        return True

    def reconcile_orphan(self) -> bool:
        """Retry a durable cleanup receipt even when every candidate is quarantined."""
        with self._singleflight():
            return self._cleanup_orphan()

    def _run_once(self, *, source: str, context: dict, symbols: list[str], forensic: bool = False) -> dict:
        payload = encode({"source": source, "context": context})
        if len(payload) > MAX_INPUT:
            raise SandboxError("sandbox_input_limit")
        with self._singleflight():
            self.preflight()
            self._cleanup_orphan()
            orphan_file = self.state_dir / "sandbox.active"
            name = "docich-paper-" + uuid.uuid4().hex
            try:
                with orphan_file.open("w") as handle:
                    os.chmod(orphan_file, 0o600)
                    handle.write(name)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise SandboxError("sandbox_cleanup_unavailable") from exc
            try:
                self._command(*self._create_args(name))
                try:
                    raw = self._attach(name, payload)
                except SandboxError as exc:
                    if str(exc) == "strategy_execution_failed" and exc.diagnostics.get("container_nonzero"):
                        diagnostics = {**exc.diagnostics, **self._inspect_state(name)}
                        raise SandboxError(
                            _primary_execution_code(diagnostics, forensic=forensic), diagnostics=diagnostics
                        ) from exc
                    if str(exc) == "sandbox_timeout":
                        diagnostics = {**exc.diagnostics, **self._inspect_state(name)}
                        code = "sandbox_container_start_failed" if diagnostics.get("container_status") == "created" else "sandbox_timeout"
                        raise SandboxError(code, diagnostics=diagnostics) from exc
                    raise
                decision = validate_decision(raw, symbols)
            finally:
                # A failed cleanup leaves a durable receipt and fails this decision.
                self._remove(name)
                try:
                    orphan_file.unlink()
                except OSError as exc:
                    raise SandboxError("sandbox_cleanup_unavailable") from exc
            return decision

    def _forensic_run(self, artifact: Artifact, context: dict) -> dict:
        try:
            self._run_once(
                source=diagnostic_source(artifact.payload["source"]),
                context=context,
                symbols=artifact.payload["symbols"],
                forensic=True,
            )
        except StrategyError as exc:
            return {"attempted": True, "outcome": "failed", **_failure_snapshot(exc)}
        except Exception:
            return {
                "attempted": True,
                "outcome": "runner_error",
                "code": "strategy_diagnostic_runner_error",
            }
        return {"attempted": True, "outcome": "accepted", "code": None}

    def run(self, artifact: Artifact, context: dict) -> dict:
        if artifact.payload["image"] != self.image:
            raise SandboxError("runtime_image_mismatch")
        try:
            return self._run_once(
                source=artifact.payload["source"],
                context=context,
                symbols=artifact.payload["symbols"],
            )
        except SandboxError as primary:
            if (not primary.diagnostics.get("container_nonzero")
                    or not str(primary).startswith("strategy_")
                    or str(primary) == "strategy_memory_limit"):
                raise
            forensic = self._forensic_run(artifact, context)
            code = _final_execution_code(forensic)
            diagnostics = {
                "schema_version": 1,
                "classifier": "forensic_replay_v1",
                "error": code,
                "primary": _failure_snapshot(primary),
                "forensic": forensic,
            }
            raise SandboxError(code, diagnostics=diagnostics) from primary

    def _remove(self, name: str) -> None:
        # rm may report 'not found' after an uncertain create; inspect existence first.
        found = self._command("container", "ls", "--all", "--filter", f"name=^/{name}$", "--format", "{{.Names}}")
        if found.strip():
            self._command("rm", "--force", name)
        remaining = self._command("container", "ls", "--all", "--filter", f"name=^/{name}$", "--format", "{{.Names}}")
        if remaining.strip():
            raise SandboxError("sandbox_cleanup_failed")
