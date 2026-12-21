#!/usr/bin/env bash
set -euo pipefail
# Owner-only fixed recovery: restart only the main Soren game bridge
# (node soviet_local.mjs in /home/ubuntu/soren) and its own Chromium profile.
#
# It never touches the common overlay/audio/stream services, hanjuku, or
# WILDCARD candidate bridges. The current Soren match is reset by design.
# No caller-supplied command is accepted; --root exists only for repo tests.

root="/home/ubuntu/soren"
state_dir=""
preflight_only=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --root)
            [[ $# -ge 2 ]] || { echo "invalid arguments" >&2; exit 2; }
            root="$2"
            shift 2
            ;;
        --state-dir)
            [[ $# -ge 2 ]] || { echo "invalid arguments" >&2; exit 2; }
            state_dir="$2"
            shift 2
            ;;
        --preflight-only)
            preflight_only=1
            shift
            ;;
        *)
            echo "no arguments accepted" >&2
            exit 2
            ;;
    esac
done

exec python3 - "$root" "$state_dir" "$preflight_only" <<'PY'
import glob
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(sys.argv[1]).resolve()
STATE_DIR = Path(
    sys.argv[2]
    or os.environ.get("DOCICH_STATE_DIR")
    or "/home/ubuntu/docich/run-soren-live"
).resolve()
PREFLIGHT_ONLY = sys.argv[3] == "1"
SERVE_PORT = 8080
CDP_PORT = 9222
LOCK = ROOT / "tmp/state/.runtime_recovery.lock"
STAGE = [0]


def stage(number):
    STAGE[0] = number


class Refused(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def read_env():
    global SERVE_PORT, CDP_PORT
    path = ROOT / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return
    values = {}
    for line in lines:
        match = re.match(r"^([A-Z0-9_]+)=(.*)$", line)
        if not match:
            continue
        key, value = match.groups()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    for key, current in (("SOREN_SERVE_PORT", SERVE_PORT), ("SOREN_CDP_PORT", CDP_PORT)):
        raw = values.get(key, "")
        if raw.isdigit() and 1 <= int(raw) <= 65535:
            if key == "SOREN_SERVE_PORT":
                SERVE_PORT = int(raw)
            else:
                CDP_PORT = int(raw)


def cmdline(pid):
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()


def cwd_of(pid):
    try:
        return os.readlink(Path("/proc") / str(pid) / "cwd")
    except OSError:
        return ""


def bridge_pids():
    pids = []
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:
        return pids
    serve_holders = set(port_pids(SERVE_PORT))
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        command = cmdline(pid)
        if "soviet_local.mjs" not in command or "node" not in command:
            continue
        if cwd_of(pid) == str(ROOT) or pid in serve_holders:
            pids.append(pid)
    return sorted(pids)


def port_pids(port):
    try:
        proc = subprocess.run(
            ["lsof", "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for token in proc.stdout.split():
        if token.isdigit():
            out.append(int(token))
    return out


def bridge_parked():
    directory = ROOT / "tmp/state/game_lifecycle"
    try:
        request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        ack = json.loads((directory / "ack.json").read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(request, dict) or not isinstance(ack, dict):
        return False
    status = ack.get("status")
    if status == "stopped":
        return True
    if status in ("stop_requested", "resume_requested", "stopping"):
        try:
            return float(request.get("deadline_epoch")) > time.time()
        except (TypeError, ValueError):
            return False
    return False


def acquire_lease():
    try:
        LOCK.mkdir()
    except FileExistsError:
        try:
            age = time.time() - LOCK.stat().st_mtime
        except OSError:
            age = 9999
        if age < 120:
            raise Refused(12, "recovery lease busy")
        try:
            if LOCK.is_dir():
                shutil.rmtree(LOCK, ignore_errors=True)
            else:
                LOCK.unlink()
        except OSError:
            raise Refused(12, "recovery lease unavailable")
        try:
            LOCK.mkdir()
        except OSError:
            raise Refused(12, "recovery lease busy")
    except OSError:
        raise Refused(12, "recovery lease unavailable")
    try:
        (LOCK / "owner").write_text(
            "restart_soren_bridge %d %d\n" % (os.getpid(), int(time.time())),
            encoding="utf-8",
        )
    except OSError:
        release_lease()
        raise Refused(12, "recovery lease unavailable")


def release_lease():
    shutil.rmtree(LOCK, ignore_errors=True)


def kill_profile_chromium(profile):
    needles = {
        str(profile),
        os.path.realpath(str(profile)),
        "soviet_local_chromium_profile",
    }
    def targets():
        out = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid in (os.getpid(), os.getppid()):
                continue
            command = cmdline(pid)
            if command and any(needle and needle in command for needle in needles):
                out.append(pid)
        return out
    for pid in targets():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 3
    while time.time() < deadline and targets():
        time.sleep(0.2)
    for pid in targets():
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return targets()


def clean_profile(profile):
    for pref in glob.glob(os.path.join(str(profile), "*", "Preferences")):
        try:
            with open(pref, encoding="utf-8") as fh:
                data = json.load(fh)
            prof = data.setdefault("profile", {})
            if prof.get("exit_type") != "Normal" or prof.get("exited_clean") is not True:
                prof["exit_type"] = "Normal"
                prof["exited_clean"] = True
                tmp = pref + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, pref)
        except Exception:
            pass


def state_age():
    try:
        return time.time() - (ROOT / "game_state.json").stat().st_mtime
    except OSError:
        return 9999


def read_yield_state():
    try:
        state = json.loads((ROOT / "tmp/state/broadcast_yield.json").read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(state, dict) or state.get("active") is not True:
        return {}
    expires = state.get("expires_at")
    if type(expires) not in (int, float) or not math.isfinite(expires) or expires <= 0:
        return {}
    if time.time() > expires:
        return {}
    return state


def yield_active():
    return bool(read_yield_state())


def preflight_yield_guard():
    try:
        switch = json.loads((STATE_DIR / "game_switch.json").read_text(encoding="utf-8"))
    except Exception:
        raise Refused(20, "game_switch canonical state unavailable")
    if not isinstance(switch, dict):
        raise Refused(20, "game_switch canonical state is not an object")
    if switch.get("phase") != "ready":
        raise Refused(20, "game_switch canonical state is not ready")
    active = switch.get("active")
    active_game = active.get("game") if isinstance(active, dict) else None
    if not isinstance(active_game, str) or not active_game:
        raise Refused(20, "game_switch active game unavailable")
    if active_game == "sorengame":
        if read_yield_state():
            raise Refused(19, "stale active broadcast_yield while sorengame is active")
        return False
    yield_state = read_yield_state()
    if (not yield_state or not isinstance(yield_state.get("corner"), str)
            or not yield_state.get("corner")):
        raise Refused(
            19,
            "broadcast_yield missing or expired while non-sorengame corner is active; "
            "restore yield before restarting bridge",
        )
    return True


def run():
    stage(1)
    if not ROOT.is_dir() or not (ROOT / "soviet_local.mjs").is_file():
        raise Refused(10, "production Soren root unavailable")
    stage(2)
    read_env()
    stage(3)
    if bridge_parked():
        raise Refused(11, "game lifecycle bridge is parked")
    stage(4)
    expected_yield = preflight_yield_guard()
    if PREFLIGHT_ONLY:
        return 0
    old_pids = bridge_pids()
    stage(5)
    acquire_lease()
    try:
        stage(6)
        profile_raw = ""
        try:
            for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
                match = re.match(r"^SOREN_LOCAL_USER_DATA_DIR=(.*)$", line)
                if match:
                    profile_raw = match.group(1).strip().strip("\"'")
        except (OSError, UnicodeDecodeError):
            pass
        if not profile_raw:
            profile_raw = "tmp/soviet_local_chromium_profile"
        profile = Path(profile_raw)
        if not profile.is_absolute():
            profile = ROOT / profile
        stage(7)
        for pid in old_pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if old_pids:
            time.sleep(1)
            survivors = [pid for pid in old_pids if (Path("/proc") / str(pid)).exists()]
            if survivors:
                raise Refused(18, "main Soren bridge kill incomplete")
        stage(8)
        tmux_bin = shutil.which("tmux") or ""
        if tmux_bin:
            try:
                subprocess.run(
                    [tmux_bin, "kill-session", "-t", "soren_bridge"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    check=False, timeout=10,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        stage(9)
        remaining_chrome = kill_profile_chromium(profile)
        if remaining_chrome:
            raise Refused(17, "bridge chromium cleanup incomplete")
        stage(10)
        clean_profile(profile)
        stage(11)
        deadline = time.time() + 15
        while time.time() < deadline and (port_pids(SERVE_PORT) or port_pids(CDP_PORT)):
            time.sleep(0.5)
        stage(12)
        for port in (SERVE_PORT, CDP_PORT):
            holders = port_pids(port)
            if not holders:
                continue
            pid = holders[0]
            command = cmdline(pid)
            if port == SERVE_PORT and "soviet_local.mjs" in command:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                time.sleep(1)
                continue
            if port == CDP_PORT and (
                "soviet_local_chromium_profile" in command
                or "--remote-debugging-port=%d" % CDP_PORT in command
            ):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
                time.sleep(1)
                continue
            raise Refused(13, "port held by foreign process")
        if port_pids(SERVE_PORT) or port_pids(CDP_PORT):
            raise Refused(13, "bridge ports still held")
        stage(13)
        log = ROOT / "tmp/soviet_local.log"
        try:
            if log.is_file() and log.stat().st_size > 0:
                backup = ROOT / "tmp/debug/soviet_local.log.pre-restart-%d" % int(time.time())
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(log, backup)
        except Exception:
            pass
        stage(14)
        try:
            cmd = (
                "cd %s && set -a && . ./.env && set +a && "
                "exec %s soviet_local.mjs > %s 2>&1"
                % (
                    shlex_quote(str(ROOT)),
                    shlex_quote(shutil.which("node") or "/usr/bin/node"),
                    shlex_quote(str(log)),
                )
            )
        except Exception:
            raise Refused(16, "bridge command build failed")
        launched = False
        if tmux_bin:
            try:
                result = subprocess.run(
                    [tmux_bin, "new-session", "-d", "-s", "soren_bridge", cmd],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    check=False, timeout=15,
                )
                launched = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                launched = False
        if not launched:
            try:
                subprocess.Popen(
                    ["/bin/bash", "-c", cmd],
                    cwd=str(ROOT), stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                launched = True
            except OSError:
                launched = False
        if not launched:
            raise Refused(15, "bridge launch failed")
        stage(15)
        verify_deadline = time.time() + 150
        new_pid = None
        while time.time() < verify_deadline:
            time.sleep(2)
            current = bridge_pids()
            fresh = [pid for pid in current if pid not in old_pids]
            if not fresh:
                continue
            if not port_pids(SERVE_PORT) or not port_pids(CDP_PORT):
                continue
            if not (ROOT / "tmp/cdp_endpoint.json").is_file():
                continue
            if state_age() >= 30:
                continue
            try:
                tail = log.read_text(encoding="utf-8", errors="replace")[-65536:]
            except OSError:
                tail = ""
            if re.search(r"Target page, context or browser has been closed|browser has been closed|EADDRINUSE|^Node\.js v", tail, re.M):
                continue
            if expected_yield and (
                "BGM volume set to 0" not in tail or "SE volume set to 0" not in tail
            ):
                continue
            if expected_yield and not read_yield_state():
                continue
            new_pid = fresh[0]
            break
        if new_pid is None:
            raise Refused(14, "bridge restart verification failed")
        print("restarted main Soren bridge old=%s new=%s" % (",".join(map(str, old_pids)), new_pid))
        return 0
    finally:
        release_lease()


def shlex_quote(value):
    return "'" + value.replace("'", "'\"'\"'") + "'"


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except Refused as exc:
        print("restart_soren_bridge: %s" % exc.reason, file=sys.stderr)
        raise SystemExit(exc.code)
    except Exception as exc:
        print(
            "restart_soren_bridge: unexpected failure at stage %d (%s)"
            % (STAGE[0], type(exc).__name__),
            file=sys.stderr,
        )
        raise SystemExit(30 + STAGE[0])
PY
