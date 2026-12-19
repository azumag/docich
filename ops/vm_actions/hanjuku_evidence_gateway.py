#!/usr/bin/env python3
"""Fixed, installed-only SSH operation for completed Hanjuku evidence and bounded candidate queries.

No shell, caller paths, remote destinations, diagnostics projection or runtime
code imports. Activation requires the owner to upgrade the root-owned gateway.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import signal
import stat
import subprocess
import sys
import time
import types

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateway as drift_gateway


class EvidenceError(ValueError):
    """Fixed, source-content-free failure code used by the stable shim."""


# Repository-test imports load the sibling helper only when this module itself
# is being run from a source checkout. The installed shim intentionally has no
# such dependency: production operations load the exact requested commit below.
evidence = None
if Path(__file__).resolve().parent.parent.name == "ops":
    try:
        import hanjuku_evidence as evidence
        evidence.EvidenceError = EvidenceError
    except ImportError:
        evidence = None

OPERATION = "hanjuku_evidence"
QUERY_OPERATION = "hanjuku_evidence_query"
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
CONFIG = Path("/etc/azumag-vm-ops.json")
PRODUCTION = Path("/home/ubuntu/docich")
OPERATIONS_STATE = Path("/home/ubuntu/.local/state/github-vm-ops")
INSTALL = Path("/usr/local/libexec/azumag-vm-ops")
TRUSTED_UID = 0
MAX_REQUEST = 24 * 1024
MAX_CIPHERTEXT = 33 * 1024 * 1024
RUN_ID_RE = re.compile(r"g([1-9][0-9]{0,17})-[0-9a-f]{8}\Z")
MAX_QUERY_JSON = 64 * 1024
MAX_CANDIDATES = 20
MAX_RUNTIME_ENTRIES = 4096
TRUSTED_INTERFACE_FILES = (
    "gateway_entry.py", "gateway.py", "ops_brief.py", "projection_io.py",
    "hanjuku_evidence_gateway.py",
)


def parse_command(command):
    if not isinstance(command, str) or len(command) > 256:
        raise EvidenceError("invalid_command")
    parts = command.split(" ")
    if (len(parts) != 4 or parts[:3] != [OPERATION, "docich", "production"]
            or not SHA_RE.fullmatch(parts[3])):
        raise EvidenceError("invalid_command")
    return parts[3]


def parse_query_command(command):
    if not isinstance(command, str) or len(command) > 320:
        raise EvidenceError("invalid_command")
    parts = command.split(" ")
    if (len(parts) == 5 and parts[:3] == [QUERY_OPERATION, "docich", "production"]
            and SHA_RE.fullmatch(parts[3]) and parts[4] == "list"):
        return parts[3], "list", None
    if (len(parts) == 6 and parts[:3] == [QUERY_OPERATION, "docich", "production"]
            and SHA_RE.fullmatch(parts[3]) and parts[4] == "export"
            and RUN_ID_RE.fullmatch(parts[5])):
        return parts[3], "export", parts[5]
    raise EvidenceError("invalid_command")


def parse_request(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_REQUEST:
        raise EvidenceError("invalid_request")
    data = evidence._json(raw)
    if (not isinstance(data, dict) or set(data) != {"schema", "runtime_id", "recipient"}
            or type(data["schema"]) is not int or data["schema"] != 1
            or not isinstance(data["runtime_id"], str)
            or not evidence.RUN_ID.fullmatch(data["runtime_id"])
            or not isinstance(data["recipient"], str)):
        raise EvidenceError("invalid_request")
    try:
        cert = data["recipient"].encode("ascii")
    except UnicodeError:
        raise EvidenceError("invalid_recipient") from None
    # The existing encryptor validates PEM framing and RSA-OAEP compatibility.
    # This runs before any source-state access.
    evidence.encrypt(b"recipient-validation", cert)
    return data["runtime_id"], cert


def _trusted_read(path, limit):
    try:
        return drift_gateway._trusted_source_read(path, trusted_uid=TRUSTED_UID, limit=limit)
    except ValueError as exc:
        code = str(exc)
        if not re.fullmatch(r"[a-z0-9_]{1,64}\Z", code):
            code = "untrusted_installation"
        raise EvidenceError(code) from None

def load_config(path):
    if Path(path) != CONFIG:
        raise EvidenceError("invalid_configuration")
    try:
        cfg = json.loads(_trusted_read(CONFIG, 64 * 1024))
    except (UnicodeError, json.JSONDecodeError):
        raise EvidenceError("invalid_configuration") from None
    if (not isinstance(cfg, dict) or cfg.get("state") != str(OPERATIONS_STATE)
            or not isinstance(cfg.get("repos"), dict) or set(cfg["repos"]) != {"docich"}
            or not isinstance(cfg["repos"]["docich"], dict)
            or cfg["repos"]["docich"].get("production") != str(PRODUCTION)
            or cfg["repos"]["docich"].get("mode") != "git"):
        raise EvidenceError("invalid_configuration")
    return cfg

def _open_directory(path):
    """Open every component of a fixed directory without following symlinks."""
    flags = (os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
             | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    path = Path(os.path.abspath(path))
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except Exception:
        os.close(fd)
        raise


@contextmanager
def operations_lock():
    # Reuse the existing deployment lock, read-only and non-blocking. Never
    # create a new lock or install/repair/bootstrap a missing registration.
    flags = os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    parent = _open_directory(OPERATIONS_STATE)
    try:
        fd = os.open("vm-operations.lock", flags, dir_fd=parent)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise EvidenceError("unsafe_lock")
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            named = os.stat("vm-operations.lock", dir_fd=parent, follow_symlinks=False)
            if (named.st_dev, named.st_ino) != (meta.st_dev, meta.st_ino):
                raise EvidenceError("source_changed")
            yield
            named = os.stat("vm-operations.lock", dir_fd=parent, follow_symlinks=False)
            if (named.st_dev, named.st_ino) != (meta.st_dev, meta.st_ino):
                raise EvidenceError("source_changed")
        finally:
            os.close(fd)
    finally:
        os.close(parent)

def _checkout_source(sha, name, limit):
    result = subprocess.run(
        ["/usr/bin/git", "-C", str(PRODUCTION), "-c", "core.hooksPath=/dev/null",
         "show", f"{sha}:ops/vm_actions/{name}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=10, check=False,
        env={"PATH": "/usr/bin:/bin", "LANG": "C", "GIT_OPTIONAL_LOCKS": "0"},
    )
    if result.returncode != 0 or len(result.stdout) > limit:
        raise EvidenceError("evidence_source_unavailable")
    return result.stdout


def load_checkout_evidence(sha):
    """Load unprivileged archive assembly from the exact verified checkout commit."""
    raw = _checkout_source(sha, "hanjuku_evidence.py", 256 * 1024)
    module = types.ModuleType("hanjuku_evidence_checkout")
    module.__file__ = str(PRODUCTION / "ops/vm_actions/hanjuku_evidence.py")
    try:
        exec(compile(raw, module.__file__, "exec"), module.__dict__)
    except Exception:
        raise EvidenceError("evidence_source_invalid") from None
    module.EvidenceError = EvidenceError
    return module


def activate_checkout_evidence(sha):
    global evidence
    evidence = load_checkout_evidence(sha)
    return evidence


def verify_gateway_contract(cfg, sha):
    try:
        contract = drift_gateway.installed_contract_status(
            cfg, "docich", sha, install_dir=INSTALL, trusted_uid=TRUSTED_UID)
    except ValueError as exc:
        code = str(exc)
        if not re.fullmatch(r"[a-z0-9_]{1,64}\Z", code):
            code = "gateway_contract_invalid"
        raise EvidenceError(code) from None
    if contract is not None and not contract["gateway_contract_compatible"]:
        raise EvidenceError("gateway_contract_incompatible")
    return drift_gateway.public_contract_metadata(contract)


def warn_gateway_sha_differs(notice):
    if notice is None:
        return
    print(
        "gateway_sha_differs=true "
        f"installed_sha={notice['installed_sha']} "
        f"checkout_sha={notice['checkout_sha']} "
        f"contract_version={notice['gateway_contract_version']} "
        f"required_version={notice['required_gateway_contract_version']}",
        file=sys.stderr,
    )


def query_payload_with_notice(payload, notice):
    if notice is None:
        return payload
    data = evidence._json(payload)
    data.update(notice)
    return evidence._dump(data)

def _ready(core, cfg, sha):
    result = core.status_result(cfg, "docich", "production", sha)
    if result.get("status") != "configured" or result.get("sha") != sha:
        raise EvidenceError("production_unverified")


def _completed_candidates(state_dir):
    root = Path(state_dir)
    deadline = time.monotonic() + 3
    with evidence._directory(root) as root_fd, evidence._child(root_fd, "locks") as locks_fd:
        lock = os.open("game-switch.lock", evidence.FLAGS, dir_fd=locks_fd)
        try:
            lock_meta = os.fstat(lock)
            if not stat.S_ISREG(lock_meta.st_mode) or lock_meta.st_nlink != 1:
                raise EvidenceError("unsafe_lock")
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            before = evidence._read(root_fd, "game_switch.json", evidence.MAX_JSON)
            canonical = evidence._json(before)
            # Validate the canonical state once before enumerating old runtimes.
            evidence._inactive(canonical, "")
            candidates = []
            with evidence._child(root_fd, "runtimes") as runtimes_fd:
                names = []
                with os.scandir(runtimes_fd) as entries:
                    for index, item in enumerate(entries):
                        if index >= MAX_RUNTIME_ENTRIES:
                            raise EvidenceError("runtime_scan_limit")
                        names.append(item.name)
                for name in names:
                    if time.monotonic() > deadline:
                        raise EvidenceError("query_budget_exceeded")
                    match = evidence.RUN_ID.fullmatch(name)
                    if not match:
                        continue
                    try:
                        evidence._inactive(canonical, name)
                    except EvidenceError as exc:
                        if str(exc) == "runtime_active":
                            continue
                        raise
                    try:
                        with evidence._child(runtimes_fd, name) as runtime_fd:
                            run_raw = evidence._read(runtime_fd, "hanjuku_run.json", evidence.MAX_JSON)
                            run = evidence._json(run_raw)
                            evidence.terminal_identity(run, name)
                            if evidence._read(runtime_fd, "hanjuku_run.json", evidence.MAX_JSON) != run_raw:
                                raise EvidenceError("source_changed")
                            opened = os.fstat(runtime_fd)
                            named = os.stat(name, dir_fd=runtimes_fd, follow_symlinks=False)
                            if (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
                                raise EvidenceError("source_changed")
                    except (OSError, EvidenceError):
                        continue
                    observations = run.get("observations", 0)
                    actions_sent = run.get("actions_sent", 0)
                    candidates.append({
                        "runtime_id": name,
                        "generation": int(match[1]),
                        "terminal_reason": run.get("terminal_reason"),
                        "observations": observations
                        if type(observations) is int and observations >= 0 else None,
                        "actions_sent": actions_sent
                        if type(actions_sent) is int and actions_sent >= 0 else None,
                    })
            if time.monotonic() > deadline:
                raise EvidenceError("query_budget_exceeded")
            if evidence._read(root_fd, "game_switch.json", evidence.MAX_JSON) != before:
                raise EvidenceError("source_changed")
            named_lock = os.stat("game-switch.lock", dir_fd=locks_fd, follow_symlinks=False)
            if (named_lock.st_dev, named_lock.st_ino) != (lock_meta.st_dev, lock_meta.st_ino):
                raise EvidenceError("source_changed")
        finally:
            os.close(lock)
    candidates.sort(key=lambda item: item["generation"], reverse=True)
    return evidence._dump({
        "schema": 1,
        "status": "ok",
        "runtimes": candidates[:MAX_CANDIDATES],
        "truncated": len(candidates) > MAX_CANDIDATES,
    })


def query(core, config_path, command):
    sha, mode, runtime_id = parse_query_command(command)
    cfg = load_config(config_path)
    with operations_lock():
        _ready(core, cfg, sha)
        notice = verify_gateway_contract(cfg, sha)
        activate_checkout_evidence(sha)
        if mode == "list":
            payload = _completed_candidates(PRODUCTION / "run-soren-live")
            payload = query_payload_with_notice(payload, notice)
            if not 0 < len(payload) <= MAX_QUERY_JSON:
                raise EvidenceError("query_too_large")
        else:
            identity, data, missing = evidence.snapshot(
                PRODUCTION / "run-soren-live", runtime_id
            )
            payload = evidence.build_archive(identity, data, missing)
            if not 0 < len(payload) <= evidence.MAX_TOTAL:
                raise EvidenceError("archive_too_large")
        _ready(core, cfg, sha)
        warn_gateway_sha_differs(notice)
    return payload


def export(core, config_path, command, raw):
    sha = parse_command(command)
    cfg = load_config(config_path)
    with operations_lock():
        _ready(core, cfg, sha)
        notice = verify_gateway_contract(cfg, sha)
        activate_checkout_evidence(sha)
        runtime_id, cert = parse_request(raw)
        identity, data, missing = evidence.snapshot(PRODUCTION / "run-soren-live", runtime_id)
        ciphertext = evidence.encrypt(evidence.build_archive(identity, data, missing), cert)
        if not 0 < len(ciphertext) <= MAX_CIPHERTEXT:
            raise EvidenceError("ciphertext_too_large")
        _ready(core, cfg, sha)
        warn_gateway_sha_differs(notice)
    return ciphertext


def main(core, config_path):
    # Limits apply only to this one exporter process, never to the shared game
    # or the legacy gateway operations. No VMOPS_TESTING/environment bypass.
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        signal.alarm(120)
        os.environ["GIT_OPTIONAL_LOCKS"] = "0"
        os.environ["PATH"] = "/usr/bin:/bin"
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
        command = os.environ.get("SSH_ORIGINAL_COMMAND", "")
        if command.split(" ")[:1] == [QUERY_OPERATION]:
            payload = query(core, config_path, command)
        else:
            raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
            payload = export(core, config_path, command, raw)
        signal.alarm(0)
    except EvidenceError as exc:
        # EvidenceError values are fixed machine-readable codes by contract.
        # Publish only the finite code shape so a mismatch is diagnosable
        # without exposing request bytes, paths, or source evidence.
        code = str(exc)
        if not re.fullmatch(r"[a-z0-9_]{1,64}\Z", code):
            code = "operation_rejected"
        print(f"Hanjuku evidence operation rejected: {code}", file=sys.stderr)
        return 1
    except Exception:
        # Do not write exception details, request bytes, or source evidence to
        # the legacy gateway's private exec/error log either.
        print("Hanjuku evidence operation rejected", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()
    return 0
