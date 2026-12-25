"""無人の定型復旧。owner が席を外していても、検証済みの復旧だけを自動で実行する。

30分ごとの ``docich-auto-recovery.timer`` から呼ばれる。健全なら1回の判定で終わり、
異常があるときだけ1分ごとに見直して復旧を進める。1 tick で実行する操作は最大1つ。どの操作も既存の fail-closed な復旧経路をそのまま使い、ここでは「いつ・
何回まで試すか」だけを決める。

- 同じ異常が ``grace`` 秒続いたときだけ動く(通常の切替途中には触れない)。
- 同じ異常への試行は ``BACKOFF`` の回数まで。使い切ったら人の判断に残す。
- 固まった盤面や死んだ runtime は、試合を捨ててでも復旧する(2026-12-24 owner 決定)。
  ただし「止まっている」「プロセスが全て無い」を証明できたときだけ。
- 使い切っても直らないときは視聴者アンケートで聞き、賛成が多ければもう1回だけ試す。
- 証拠が足りないラッチは強制解除しない(アンケートの結果でも行わない)。
- owner が ``stop`` で止めた状態と、lifecycle 以外が置いた pause は尊重する。
- ``<state_dir>/auto_recovery.disabled`` があれば何もしない(緊急停止)。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Callable

from . import procs
from .game_switch import GameSwitchStore, RuntimeSpec, atomic_write_json
from .hanjuku_family import is_hanjuku

BASE_GAME = "sorengame"
STATE_FILE = "auto_recovery.json"
DISABLE_FILE = "auto_recovery.disabled"
# 1回目の後 5分、2回目の後 15分 ... 要素数+1 が同じ異常への試行上限。
BACKOFF = (300.0, 900.0, 1800.0, 3600.0)
ATTEMPT_LIMIT = len(BACKOFF) + 1
# 復旧が別の失敗へ移るだけのとき(failed -> idle -> failed)に回数が戻らないよう、
# これだけ健全が続くまで試行の記録を捨てない。
HEALTHY_RESET_S = 1800.0
SCRIPT_TIMEOUT_S = 900.0
# 異常を見つけた回だけ、この間隔で見直しながらこの時間まで追う。最長の grace(15分)と
# 多段の復旧(片付け -> 起動 -> ラッチ解除)を、次のタイマーを待たずに終えるため。
FOLLOW_INTERVAL_S = 60.0
FOLLOW_LIMIT_S = 1500.0
# 試行を使い切った異常について視聴者に聞く。同じ異常で聞き直すのは2時間に1回まで。
POLL_DURATION_S = 120
POLL_STALE_S = 600.0
POLL_REPEAT_S = 7200.0
# 結果の履歴。診断経由で corner monitor が Issue に反映する(auto_recovery_issue.py)。
POLL_HISTORY = 6
POLL_CHOICES = ("もう一度復旧を試す", "このまま待つ")
POLL_LABELS = {
    "plane-recover": "ゲーム切替の失敗", "loop-pause": "ゲームの一時停止",
    "base-game": "ソ連ゲームの停止", "rotation-latch": "コーナー進行の停止",
    "yield-unpark": "裏のソ連ゲームの停止", "soren-round": "ソ連ゲームの固まり",
    "rotation-unowned": "コーナー開始前の停止",
    "hanjuku-dead": "半熟英雄の停止", "dead-runtime": "ゲームの停止",
    "bgm-mute": "BGMの無音",
}
# recover_soren_round.sh の preflight と同じ閾値。script 側でも同じ条件を再検証する。
FROZEN_BOARD_S = {"STOP": 600.0, "GAMEOVER": 600.0, "MOVE": 1800.0}
# recover_soren_yield.py の「この corner は対象外」。再試行しても変わらない。
YIELD_NOT_APPLICABLE = frozenset({81, 82, 83})
# Only these manager families are reviewed write-ahead owners: their state row,
# including rotation_request_id, is written before any game-switch request or
# corner-owned runtime start. Shared ``cmd_up`` preparation may run first, but it
# is idempotent display/audio/stream infrastructure rather than the corner runtime.
# Other corner adapters may legitimately create their owner row later in startup,
# so "no row" is not proof that stopping the rotation service is safe for them.
WRITE_AHEAD_OWNER_ADAPTERS = frozenset({"game", "text_game", "nethack", "meriken"})
# Every reviewed oneshot that may execute the same rolling rotation tick.  The
# pid's cgroup decides which one to stop; a manually started rotation is not
# killed by the unattended recovery.
ROTATION_EXECUTION_UNITS = (
    "docich-corner-rotation.service",
    "docich-retro-corner.service",
    "docich-paper-corner.service",
)


def make_owner_state_file_resolver(catalog, adapter_factory):
    """write-ahead が証明済みの adapter だけ、owner state path を引く。

    catalog 読込や adapter 生成に失敗した corner は ``None`` にする。復旧側は
    ``None`` を「対象外/不明」として触らない。ここで例外を上げると、1つの
    corner の設定事故が無関係な自動復旧全体を止めてしまう。
    """
    def resolve(corner_id):
        try:
            spec = catalog.get(corner_id)
            if spec is None or spec.adapter not in WRITE_AHEAD_OWNER_ADAPTERS:
                return None
            path = getattr(adapter_factory(spec), "state_path", None)
            return path if isinstance(path, Path) else None
        except Exception:
            return None
    return resolve


@dataclass(frozen=True)
class Fault:
    rule: str
    signature: str
    grace: float
    # ``signature`` はプロセス世代まで含めて grace を判定し、
    # ``attempt_key`` は同じ予約への試行回数を数える。通常は同じ。
    attempt_key: str | None = None


def _read(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class AutoRecovery:
    def __init__(self, state_dir, repo_root, soren_root, coordinator, *,
                 rotation_enabled: Callable[[], bool],
                 clock: Callable[[], float] = time.time,
                 run_script=None, release_pause=None,
                 runtime_dead=None, bgm_muted=None,
                 owner_state_file=None, rotation_unit_stopper=None, proc_root="/proc",
                 poll_client: Callable[[], object | None] = lambda: None):
        self.state_dir = Path(state_dir)
        self.repo_root = Path(repo_root)
        self.soren_root = Path(soren_root)
        self.coordinator = coordinator
        self.rotation_enabled = rotation_enabled
        self.clock = clock
        self.store = GameSwitchStore(self.state_dir)
        self._run_script = run_script or self._bash
        self._release_pause = release_pause or self._release_orphan_pause
        self._runtime_dead = runtime_dead or self._prove_runtime_dead
        self._bgm_muted = bgm_muted or self._owned_bgm_muted
        self._owner_state_file = owner_state_file or (lambda corner: None)
        self._rotation_unit_stopper = rotation_unit_stopper or self._systemctl_stop_rotation_unit
        self.proc_root = Path(proc_root)
        self._poll_client = poll_client

    # -- 検知(読み取りのみ) ------------------------------------------------

    def detect(self) -> tuple[Fault | None, dict]:
        with self.store.lock(exclusive=False, blocking=False):
            plane, missing = self.store.canonical.load()
            receipts = list(self.store.receipts.receipts())
        if missing:
            return None, {}
        return self._classify(plane, receipts), plane

    def _classify(self, plane, receipts) -> Fault | None:
        phase = plane.get("phase")
        if phase == "failed":
            # rotation 自身の plane recovery が先に試すので、長めに待つ。
            return Fault("plane-recover", "failed", 600.0)
        if phase == "idle" and plane.get("retiring"):
            return Fault("plane-recover", "retiring", 120.0)
        if phase == "idle":
            owner = self._lifecycle_pause_owner()
            if owner:
                return Fault("loop-pause", owner, 180.0)
            if self._base_game_lost(receipts):
                return Fault("base-game", "idle", 120.0)
        active = plane.get("active") or {}
        # draining も含める: 固まった試合は境界へ到達できず、切替ごと時間切れになる。
        if phase in {"ready", "draining"} and active.get("game") == BASE_GAME:
            if self._board_frozen():
                return Fault("soren-round", "frozen", 60.0)
        if phase not in {"idle", "ready"}:
            return None  # 切替中は maintain-fifo が担当する。
        if phase == "ready" and active and active.get("game") != BASE_GAME:
            if self._runtime_dead(active):
                rule = "hanjuku-dead" if is_hanjuku(active.get("game")) else "dead-runtime"
                # コーナー側の manager が自分で終わらせる時間を先に与える。
                return Fault(rule, str(active.get("runtime_id")), 300.0)
        rotation = _read(self.state_dir / "corner_rotation.json") or {}
        if rotation.get("status") == "recovery_required" and self.rotation_enabled():
            slot = rotation.get("pending") or rotation.get("manual_pending") or {}
            return Fault("rotation-latch", str(slot.get("request_id")), 600.0)
        if self.rotation_enabled():
            unowned = self._unowned_rotation_prestart(rotation)
            if unowned is not None:
                # program_slot の boundary 待ちは最大10分なので、15分は通常開始を
                # 確実に越える。この grace は予約年齢へ繰り込まない。stop 後の
                # retry は別 pid の署名として検知し直し、通常の boundary 待ちを
                # 完了する時間を得る必要があるためである。
                return Fault("rotation-unowned", unowned, 900.0,
                             attempt_key=unowned.rsplit(":", 1)[0])
        if phase == "ready" and active.get("game") != BASE_GAME:
            ack = _read(self.soren_root / "tmp/state/game_lifecycle/ack.json") or {}
            if ack.get("status") == "stopped":
                return Fault("yield-unpark",
                             f"{active.get('runtime_id')}:{ack.get('request_id')}", 300.0)
        if not self._mute_intended() and self._bgm_muted():
            return Fault("bgm-mute", "muted", 120.0)
        return None

    def _board_frozen(self) -> bool:
        path = self.soren_root / "game_state.json"
        limit = FROZEN_BOARD_S.get(str((_read(path) or {}).get("state")))
        try:
            return limit is not None and self.clock() - path.stat().st_mtime >= limit
        except OSError:
            return False

    def _prove_runtime_dead(self, active) -> bool:
        """生存確認が偽で、かつ所有プロセスが1つも無いと証明できたときだけ真。"""
        coordinator = self.coordinator
        try:
            deadline = time.monotonic() + 20.0
            adapter = coordinator._make_adapter(
                RuntimeSpec.from_runtime(self.state_dir, active), deadline)
            if coordinator._probe_alive(adapter, deadline) is not False:
                return False
            # RetroArch はこちらの証明を持つ(window 消滅 + command port が2回無応答)。
            provably_dead = getattr(adapter, "runtime_provably_dead", None)
            if callable(provably_dead):
                return coordinator._call_adapter(
                    lambda cancel: provably_dead(deadline, cancel), deadline,
                    coordinator.step_timeouts.probe_s, "runtime_provably_dead") is True
            return coordinator._probe_processes_gone(adapter, deadline) is True
        except Exception:
            return False

    def _mute_intended(self) -> bool:
        """意図した無音は設定だけで表される: 音量0、またはミュートの所有権フラグ。"""
        if (self.soren_root / "tmp/mute_local_bgm").exists():
            return True
        volume = None
        try:
            for line in (self.soren_root / ".env").read_text(encoding="utf-8").splitlines():
                key, sep, value = line.strip().removeprefix("export ").partition("=")
                if sep and key.strip() == "SOREN_GAME_BGM_VOLUME_PCT":
                    volume = value.split("#", 1)[0].strip().strip("\"'")
        except (OSError, UnicodeError):
            return True  # 設定が読めなければ意図を判断できないので触らない。
        try:
            return volume is not None and float(volume) <= 0
        except ValueError:
            return True

    def _owned_bgm_muted(self) -> bool:
        """復旧 script と同じ読み取り専用の判定で、所有する BGM のミュートを探す。"""
        import importlib.util
        try:
            spec = importlib.util.spec_from_file_location(
                "docich_recover_bgm_mute", self.repo_root / "ops/vm_actions/recover_bgm_mute.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            items, names = module.relist(module._pactl, module._server_argv())
            return module.select_target(items, names, Path("/proc"))[0] is not None
        except Exception:
            return False

    def _pause_text(self) -> str | None:
        path = self.soren_root / "tmp/state/soren_loop.paused"
        try:
            return path.read_text(encoding="utf-8", errors="replace").strip()
        except FileNotFoundError:
            return None
        except OSError:
            return "unreadable"

    def _lifecycle_pause_owner(self) -> str | None:
        text = self._pause_text()
        return text if text and text.startswith("lifecycle:") else None

    def _base_game_lost(self, receipts) -> bool:
        """稼働ゲーム無しが、失敗の結果であって owner の停止ではないこと。"""
        if not self.rotation_enabled() or self._pause_text() is not None or not receipts:
            return False
        if any(r.get("status") in {"queued", "accepted", "allocating"} for r in receipts):
            return False
        last = max(receipts, key=lambda r: str(r.get("updated_at") or ""))
        return last.get("operation") != "stop" and last.get("status") in {"failed", "rolled_back"}

    def _fresh_rotation_slot_heartbeat(self, pending: dict) -> int | None:
        """この予約を実行中の rotation プロセスの pid だけを返す。

        heartbeat は rotation lock の内側で 30 秒ごとに書かれる。これが新しければ、
        owner 不在は「次の tick がまだ来ていない」ではなく、実行中プロセスが owner
        state を書く前に停止しているという意味になる。逆に古い/無い heartbeat では
        単にプロセスが死んだ後なので、停止操作は何も直さない。pid を署名に含める
        ことで、stop 後の retry を同じ異常の続きと誤って短い backoff で殺さない。
        """
        from .corner_rotation import HEARTBEAT_FILE, HEARTBEAT_FRESH_S, HEARTBEAT_SCHEMA

        data = _read(self.state_dir / HEARTBEAT_FILE)
        if not isinstance(data, dict) or data.get("schema") != HEARTBEAT_SCHEMA:
            return None
        if data.get("corner") != pending.get("corner"):
            return None
        if data.get("request_id") != pending.get("request_id"):
            return None
        pid = data.get("pid")
        if type(pid) is not int or isinstance(pid, bool) or pid <= 1:
            return None
        at = data.get("at")
        if type(at) not in (int, float) or isinstance(at, bool):
            return None
        age = self.clock() - float(at)
        return pid if 0 <= age <= HEARTBEAT_FRESH_S else None

    def _unowned_rotation_prestart(self, rotation: dict | None) -> str | None:
        """owner 未作成のまま生きている dispatched slot の実行署名を返す。

        対象となった game/text_game/nethack/meriken 系の owner は game-switch 要求を
        出す前に owner state を書く(write-ahead)。したがって、対象 owner file に同じ
        request id が無い間は、この rotation プロセスはまだ corner runtime を開始
        していない。shared な display/audio/stream 準備は途中でも冪等で、corner の
        実行本体ではない。systemd unit を止めても進行中の corner を落とさない。
        owner file が読めない場合は、そこに実行中 owner がある可能性を排除
        できないので何もしない。
        """
        if not isinstance(rotation, dict) or rotation.get("status") != "running":
            return None
        pending = rotation.get("pending")
        if not isinstance(pending, dict) or pending.get("phase") != "dispatched":
            return None
        request_id = pending.get("request_id")
        corner = pending.get("corner")
        if not isinstance(request_id, str) or not request_id or not isinstance(corner, str):
            return None
        heartbeat_pid = self._fresh_rotation_slot_heartbeat(pending)
        if heartbeat_pid is None:
            return None
        try:
            path = self._owner_state_file(corner)
        except Exception:
            return None
        if not isinstance(path, Path):
            return None
        # owner state は state_dir 直下の固定 JSON だけを信用する。adapter の設定事故や
        # symlink 先のファイルを根拠に service を止めない。
        if path.parent != self.state_dir or path.is_symlink():
            return None
        signature = f"{request_id}:{heartbeat_pid}"
        if not path.exists():
            return signature
        try:
            owner = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None
        if not isinstance(owner, dict):
            return None
        if owner.get("rotation_request_id") == request_id:
            return None
        # A different non-terminal owner is not just stale metadata: the current
        # process may be reconciling or finishing that owner's runtime before it
        # writes this request.  Killing it there can interrupt the restore/switch
        # critical section, so only the same terminal states that run_rotation
        # accepts as a fresh start are proof that no owner runtime is being driven.
        if owner.get("status") not in {"idle", "completed", "interrupted"}:
            return None
        return signature

    def _process_state(self, pid: int) -> str | None:
        """Linux procfs の state 1文字だけを返す。comm の括弧は無視する。"""
        try:
            raw = (self.proc_root / str(pid) / "stat").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        if len(raw) > 4096:
            return None
        close = raw.rfind(")")
        if close < 0 or close + 2 >= len(raw):
            return None
        state = raw[close + 2]
        return state if state.isalpha() else None

    def _signal_rotation_process(self, pid: int, signum: int) -> bool:
        try:
            os.kill(pid, signum)
        except OSError:
            return False
        return True

    def _freeze_rotation_process(self, pid: int) -> bool:
        """owner 作成へ進めないよう、検証と停止信号の間だけプロセスを止める。"""
        if not self._signal_rotation_process(pid, signal.SIGSTOP):
            return False

        def cancel_pending_stop() -> bool:
            # D-state 等で SIGSTOP がまだ効いていなくても、SIGCONT は保留中の
            # stop signal を相殺する。失敗時に途中まで止まったプロセスを残さない。
            self._signal_rotation_process(pid, signal.SIGCONT)
            return False

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            state = self._process_state(pid)
            if state in {"T", "t"}:
                return True
            if state is None or state == "Z":
                return cancel_pending_stop()
            time.sleep(0.05)
        return cancel_pending_stop()

    def _rotation_unit_name(self, pid: int) -> str | None:
        """pid が属する reviewed rotation unit だけを cgroup から返す。"""
        try:
            raw = (self.proc_root / str(pid) / "cgroup").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        if len(raw) > 8192:
            return None
        components = []
        for line in raw.splitlines():
            fields = line.split(":", 2)
            if len(fields) == 3:
                components.extend(part for part in fields[2].split("/") if part)
        for unit in ROTATION_EXECUTION_UNITS:
            if unit in components:
                return unit
        return None

    def _systemctl_stop_rotation_unit(self, unit: str) -> int:
        # Timer-launched user services do not always inherit the manager bus
        # address. Use the same reviewed helper as the corner tick when it
        # submits systemd jobs; never inherit a missing/wrong bus blindly.
        env = procs.user_bus_env({"PATH": "/usr/local/bin:/usr/bin:/bin"})
        try:
            done = subprocess.run(
                ["systemctl", "--user", "--no-block", "stop", unit],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=10, env=env, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return -1
        return done.returncode

    def _stop_unowned_rotation(self, signature: str) -> str:
        """同じ owner 未作成予約の証明が残っているときだけ rotation service を止める。

        stop だけで十分: 1分ごとの timer が次の tick を起こす。restart しないのは、
        停止完了前に新しい tick が重なる経路を作らないためである。ここでも証明を
        取り直すのは、検知後の数秒間に owner 作成へ進んだり別予約へ進んだりした
        実行を止めないためである。
        """
        rotation = _read(self.state_dir / "corner_rotation.json")
        if self._unowned_rotation_prestart(rotation) != signature:
            return "refused:proof-lost"
        try:
            pid = int(signature.rsplit(":", 1)[1])
        except (IndexError, ValueError):
            return "refused:proof-lost"
        unit = self._rotation_unit_name(pid)
        if unit is None:
            return "refused:unit-unproven"
        # 検証後に詰まりが解消し、owner 作成や game-switch へ進む競合を閉じる。
        # まず SIGSTOP で実行を止め、owner 未作成を取り直してから SIGTERM を queued
        # signal として積む。unit が active な間に stop job を enqueue し、最後に
        # SIGCONT する。再開した瞬間には保留 SIGTERM が先に配達されるため、
        # プロセスは owner 作成へ戻らず、systemd 側は残った child を畳める。
        if not self._freeze_rotation_process(pid):
            return "refused:freeze-failed"
        if self._rotation_unit_name(pid) != unit:
            self._signal_rotation_process(pid, signal.SIGCONT)
            return "refused:unit-unproven"
        rotation = _read(self.state_dir / "corner_rotation.json")
        if self._unowned_rotation_prestart(rotation) != signature:
            self._signal_rotation_process(pid, signal.SIGCONT)
            return "refused:proof-lost"
        if not self._signal_rotation_process(pid, signal.SIGTERM):
            self._signal_rotation_process(pid, signal.SIGCONT)
            return "refused:signal-failed"
        try:
            result = self._rotation_unit_stopper(unit)
        finally:
            self._signal_rotation_process(pid, signal.SIGCONT)
        return f"stop:{result}"

    # -- 実行 ----------------------------------------------------------------

    def _bash(self, name: str) -> int:
        try:
            done = subprocess.run(
                ["bash", str(self.repo_root / "ops/vm_actions" / name)],
                cwd=self.repo_root, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=SCRIPT_TIMEOUT_S, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return -1
        return done.returncode

    def _release_orphan_pause(self) -> str:
        from .soren_loop_pause_recovery import OrphanedLoopPauseRelease
        result = OrphanedLoopPauseRelease(self.state_dir, self.soren_root).run()
        return f"{result['status']}:{result['reason']}"

    def _execute(self, fault: Fault, plane: dict) -> tuple[str, bool]:
        """(固定語彙の結果, これ以上試さないか) を返す。"""
        if fault.rule == "plane-recover":
            # 検知後に正規の切替が始まっていたら、writer lock 内の照合で拒否される。
            result = self.coordinator.recover(timeout_s=150.0, expected_snapshot=plane)
            return f"{result.status}:{result.error_code or 'ok'}", False
        if fault.rule == "base-game":
            result = self.coordinator.start(BASE_GAME, timeout_s=150.0)
            return f"{result.status}:{result.error_code or 'ok'}", False
        if fault.rule == "loop-pause":
            return self._release_pause(), False
        if fault.rule == "rotation-unowned":
            return self._stop_unowned_rotation(fault.signature), False
        if fault.rule == "dead-runtime":
            result = self.coordinator.recover(timeout_s=150.0, expected_snapshot=plane)
            return f"{result.status}:{result.error_code or 'ok'}", False
        script = {"rotation-latch": "recover_corner_rotation.sh",
                  "soren-round": "recover_soren_round.sh",
                  "hanjuku-dead": "recover_hanjuku_runtime.sh",
                  "bgm-mute": "recover_bgm_mute.sh"}.get(fault.rule)
        if script:
            return f"exit:{self._run_script(script)}", False
        code = self._run_script("recover_soren_yield.sh")
        return f"exit:{code}", code in YIELD_NOT_APPLICABLE

    # -- 視聴者アンケート --------------------------------------------------

    @staticmethod
    def _settle_poll(polls: list, decision: str, votes=None) -> None:
        if polls and polls[-1].get("decision") == "open":
            polls[-1]["decision"] = decision
            if votes:
                polls[-1].update(yes=votes[0], no=sum(votes[1:]))

    def _ask_viewers(self, fault: Fault, record: dict, now: float, save,
                     polls: list) -> str:
        """``polling`` / ``retry`` / ``wait``。票が読めない・同数・0票は ``wait``。"""
        from .mystery_api import APIError, poll_choice_votes
        if record.get("final"):
            return "wait"  # 対象外と確定した異常は、もう一度試しても変わらない。
        poll = record.get("poll") or {}
        asked_at = poll.get("asked_at")
        recent = isinstance(asked_at, (int, float)) and 0 <= now - asked_at < POLL_REPEAT_S
        stale = recent and now - asked_at > POLL_STALE_S
        if recent and not poll.get("id"):
            return "wait"
        try:
            client = self._poll_client()
            if client is None:
                return "wait"
            if recent:
                rows = client.list(poll["id"])
                row = next((item for item in rows if item["id"] == poll["id"]), None)
                ended = row is not None and row["status"] != "ACTIVE"
                if not ended and not stale:
                    return "polling"
                votes = (poll_choice_votes(row)
                         if ended and row["status"] != "MODERATED" else None)
                poll["id"] = None
                answer = "retry" if votes and votes[0] > sum(votes[1:]) else "wait"
                self._settle_poll(polls, answer if votes else "unreadable", votes)
                return answer
            # 作成の応答だけを失っても聞き直さないよう、先に記録する。
            self._settle_poll(polls, "unreadable")
            record["poll"] = {"asked_at": now, "id": None}
            save()
            title = f"{POLL_LABELS[fault.rule]}が自動復旧で直りません。もう一度試しますか？"
            record["poll"]["id"] = client.create(
                title, list(POLL_CHOICES), POLL_DURATION_S)[0]["id"]
            last = polls[-1] if polls else {}
            ongoing = last.get("rule") == fault.rule and last.get("recovered_at") is None
            polls.append({
                "incident": last["incident"] if ongoing else int(now),
                "rule": fault.rule, "asked_at": int(now), "decision": "open",
                "yes": None, "no": None, "recovered_at": None})
            del polls[:-POLL_HISTORY]
            return "polling"
        except APIError as exc:
            if poll.get("id") and recent:
                if not stale:
                    return "polling"  # 読み取りの一時失敗。期限までは待つ。
                poll["id"] = None
                self._settle_poll(polls, "unreadable")
                return "wait"
            if exc.rejected:
                record.pop("poll", None)  # 他のアンケート中など。次の判定で聞く。
        except Exception:
            pass
        return "wait"

    def _close_polls(self, records: dict) -> None:
        """直ったら、聞く意味の無くなったアンケートを終える。"""
        for record in records.values():
            poll = record.get("poll") or {}
            poll_id, poll["id"] = poll.get("id"), None
            if poll_id:
                try:
                    client = self._poll_client()
                    if client is not None:
                        client.end(poll_id)
                except Exception:
                    pass  # 期限で自動終了する。

    def tick(self) -> dict:
        if (self.state_dir / DISABLE_FILE).exists():
            return {"status": "disabled"}
        path = self.state_dir / STATE_FILE
        fault, plane = self.detect()
        now = self.clock()
        saved = _read(path) or {}
        records = saved.get("records")
        records = records if isinstance(records, dict) else {}
        polls = saved.get("polls")
        polls = polls if isinstance(polls, list) else []
        key = f"{fault.rule}|{fault.signature}" if fault else None
        since = saved.get("since")
        if saved.get("current", "") != key or not isinstance(since, (int, float)) or since > now:
            since = now
        if fault is None and now - since >= HEALTHY_RESET_S:
            records = {}

        def save():
            atomic_write_json(path, {"current": key, "since": since, "records": records,
                                     "polls": polls})

        if fault is None:
            self._close_polls(records)
            self._settle_poll(polls, "cancelled")
            for entry in polls:
                if entry.get("recovered_at") is None:
                    entry["recovered_at"] = int(now)
            save()
            return {"status": "healthy"}
        record_key = key
        if fault is not None and fault.attempt_key is not None:
            record_key = f"{fault.rule}|{fault.attempt_key}"
        record = records.setdefault(
            record_key, {"attempts": 0, "next_attempt_at": 0.0, "last_result": None})
        base = {"rule": fault.rule, "attempts": record["attempts"]}
        if record["attempts"] >= ATTEMPT_LIMIT:
            answer = self._ask_viewers(fault, record, now, save, polls)
            if answer != "retry":
                save()
                return {**base, "status": "polling" if answer == "polling" else "exhausted",
                        "last_result": record["last_result"]}
            record.update(attempts=ATTEMPT_LIMIT - 1, next_attempt_at=now)
        if now - since < fault.grace or now < record["next_attempt_at"]:
            save()
            return {**base, "status": "waiting"}
        # 実行前に保存する。途中で落ちても試行回数は戻らない。
        attempt = record["attempts"] + 1
        record.update(attempts=attempt, last_result="started",
                      next_attempt_at=now + BACKOFF[min(attempt, len(BACKOFF)) - 1])
        save()
        try:
            outcome, final = self._execute(fault, plane)
        except Exception as exc:  # 例外本文はパス等を含み得るので型名だけ残す。
            outcome, final = f"error:{type(exc).__name__}", False
        if final:
            record.update(attempts=ATTEMPT_LIMIT, final=True)
        record["last_result"] = outcome
        save()
        return {"status": "attempted", "rule": fault.rule, "attempts": attempt,
                "last_result": outcome}


def follow(tick: Callable[[], dict], *, sleep=time.sleep, clock=time.monotonic,
           report=lambda result: None) -> dict:
    """健全なら1回で終わる。異常(または切替中で判定不能)の間だけ見直しを続ける。"""
    from .game_switch import GameSwitchBusyError
    until = clock() + FOLLOW_LIMIT_S
    while True:
        try:
            result = tick()
        except GameSwitchBusyError:
            result = {"status": "busy"}
        report(result)
        if (result["status"] not in {"waiting", "attempted", "busy", "polling"}
                or clock() + FOLLOW_INTERVAL_S > until):
            return result
        sleep(FOLLOW_INTERVAL_S)


def main(argv=None) -> int:
    from .cli import _coordinator
    from .config import load_global
    from .corner_catalog import rotation_enabled
    from .mystery_api import configured_poll_client

    parser = argparse.ArgumentParser(prog="docich-auto-recovery")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--soren-root", type=Path, default=Path("/home/ubuntu/soren"))
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    g = load_global(root, args.config)
    # owner file の対応付けは実行カタログと adapter 実装にだけ持たせる。固定表を
    # ここへ複写すると、新しい corner 追加時に復旧対象と実装が静かにずれる。
    # adapter 生成は owner file 解決だけの遅延操作で、game runtime は起動しない。
    try:
        from .corner_adapters import make_corner_adapter
        from .corner_catalog import load_catalog
        catalog = {corner.id: corner for corner in load_catalog(g)}
    except Exception:
        catalog = {}

    owner_state_file = make_owner_state_file_resolver(
        catalog, lambda spec: make_corner_adapter(g, spec))

    worker = AutoRecovery(g.state_dir, root, args.soren_root, _coordinator(g),
                          rotation_enabled=lambda: rotation_enabled(g),
                          owner_state_file=owner_state_file,
                          poll_client=lambda: configured_poll_client(g)[0])
    follow(worker.tick, report=lambda result: print(
        json.dumps(result, sort_keys=True), flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
