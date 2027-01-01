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
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable

from . import procs
from .game_switch import GameSwitchBusyError, GameSwitchStore, RuntimeSpec, atomic_write_json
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
    "rotation-execute-overdue": "コーナー終了処理の停止",
    "hanjuku-dead": "半熟英雄の停止", "dead-runtime": "ゲームの停止",
    "switch-fifo-expired": "ゲーム切替の期限切れ停止",
    "bgm-mute": "BGMの無音",
}
# recover_soren_round.sh の preflight と同じ閾値。script 側でも同じ条件を再検証する。
FROZEN_BOARD_S = {"STOP": 600.0, "GAMEOVER": 600.0, "MOVE": 1800.0}
# recover_soren_yield.py の「この corner は対象外」。再試行しても変わらない。
YIELD_NOT_APPLICABLE = frozenset({81, 82, 83})
# systemd の既定 TimeoutStopSec 90秒を待てる上限。stop job の完了までは
# owner-start lock を保持し、停止途中の owner 作成競合を開かない。
SYSTEMCTL_STOP_TIMEOUT_S = 120
SYSTEMCTL_NO_BLOCK_TIMEOUT_S = 10
GAME_SWITCH_FIFO_SERVICE = "docich-game-switch-fifo.service"
GAME_SWITCH_FIFO_TIMER = "docich-game-switch-fifo.timer"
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

# A live slot heartbeat alone is not execution progress: the heartbeat thread
# can keep writing while ``execute()`` is wedged inside the corner.  The
# overdue proof below therefore also requires the exact owner row, its hard
# end, and a stable canonical plane that still shows the corner runtime.  In
# that shape no game-switch boundary or restore critical section is in flight;
# the active owner should notice the end within its normal poll loop.  The
# fault grace then gives it five more minutes before the process is stopped.
ROTATION_EXECUTE_OVERDUE_GRACE_S = 300.0
EXECUTE_OVERDUE_OWNER_STATUSES = frozenset({"active"})
RUNTIME_IDENTITY_KEYS = ("game", "runtime_id", "generation", "lease_id")

# The independent FIFO timer owns ordinary in-flight switches.  This fallback
# only considers the same waiting phases named by the runtime-health trigger,
# and only after a parseable canonical deadline has already passed.  Missing or
# malformed deadlines are corruption evidence, not permission to touch a switch.
SWITCH_EXPIRED_WAITING_PHASES = frozenset({"draining", "quiescing", "stopping"})
SWITCH_EXPIRED_FALLBACK_GRACE_S = 900.0


def _wall_deadline_overdue_s(value, now: float) -> float | None:
    """Seconds since a canonical wall-clock deadline, or None when unproven."""
    if not isinstance(value, str) or not value:
        return None
    try:
        deadline = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError, OverflowError):
        return None
    if deadline.tzinfo is None:
        return None
    # AutoRecovery already injects its clock for every attempt/grace decision.
    # Use the same source here as well: deadline state itself is wall-clock
    # ISO, but tests and embedders must be able to reproduce clock movement
    # without patching the process-global time module.
    overdue = now - deadline.timestamp()
    return overdue if overdue >= 0 else None


def _expired_waiting_switch_key(plane, now: float) -> str | None:
    """Stable request key for a proven expired waiting switch, else None."""
    if not isinstance(plane, dict) or plane.get("phase") not in SWITCH_EXPIRED_WAITING_PHASES:
        return None
    if _wall_deadline_overdue_s(plane.get("deadline_at"), now) is None:
        return None
    request = plane.get("request_id")
    if isinstance(request, str) and request:
        return request
    # A missing request id is already corrupt; the phase-only key only keeps
    # attempts bounded.  Recovery still uses maintain-fifo's own validation.
    return str(plane.get("phase"))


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


def make_execution_state_file_resolver(catalog, adapter_factory):
    """owner state path を execution-overdue 検証用に adapter 種別へ制限せず引く。

    write-ahead 未証明 adapter を開始前停止の証明に使ってはいけないが、
    既に exact request を持つ active owner の終了処理停止を読むだけなら
    adapter 種別は安全根拠ではない。adapter 生成に失敗した corner だけを
    対象外にし、1つの corner の設定事故で復旧全体を止めない。
    """
    def resolve(corner_id):
        try:
            spec = catalog.get(corner_id)
            if spec is None:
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
                 owner_state_file=None, execution_state_file=None,
                 rotation_unit_stopper=None, switch_fifo_restarter=None,
                 proc_root="/proc",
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
        # Backward-compatible default for tests and small embedders: without a
        # separate execution resolver, use the write-ahead resolver only.  The
        # production entrypoint passes the broader resolver explicitly.
        self._execution_state_file = execution_state_file or self._owner_state_file
        self._rotation_unit_stopper = rotation_unit_stopper or self._systemctl_stop_rotation_unit
        self._switch_fifo_restarter = switch_fifo_restarter or self._systemctl_restart_switch_fifo
        self.proc_root = Path(proc_root)
        self._poll_client = poll_client

    # -- 検知(読み取りのみ) ------------------------------------------------

    def _lockless_expired_switch_fault(self) -> tuple[Fault | None, dict | None]:
        """Read only the atomic expired-switch proof while the state lock is busy.

        Canonical state is one atomically replaced JSON document, so a narrow
        read-only fallback can inspect the last committed plane without taking
        part in the writer protocol.  Receipts are intentionally not read here:
        they are a directory of independent records and are not needed for the
        exact ``switch-fifo-expired`` proof.  Any malformed or unavailable
        state fails closed by leaving the original busy outcome unchanged.
        """
        try:
            plane, missing = self.store.canonical.load()
        except Exception:
            return None, None
        if missing:
            return None, None
        switch_key = _expired_waiting_switch_key(plane, self.clock())
        if switch_key is None:
            return None, None
        return Fault(
            "switch-fifo-expired", switch_key,
            SWITCH_EXPIRED_FALLBACK_GRACE_S, attempt_key=switch_key), plane

    def detect(self) -> tuple[Fault | None, dict]:
        try:
            with self.store.lock(exclusive=False, blocking=False):
                plane, missing = self.store.canonical.load()
                receipts = list(self.store.receipts.receipts())
        except GameSwitchBusyError:
            fault, plane = self._lockless_expired_switch_fault()
            if fault is not None and plane is not None:
                return fault, plane
            raise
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
        switch_key = _expired_waiting_switch_key(plane, self.clock())
        if switch_key is not None:
            # maintain-fifo は30秒ごとの独立 timer が先に処理する。ここでは
            # deadline 超過そのものではなく、その担当経路が15分残した停止だけを
            # 拾う。request 自体を signature にすると phase 遷移だけで grace が戻らない。
            return Fault(
                "switch-fifo-expired", switch_key,
                SWITCH_EXPIRED_FALLBACK_GRACE_S, attempt_key=switch_key)
        if phase not in {"idle", "ready"}:
            return None  # 期限前/期限不明な切替中は maintain-fifo が担当する。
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
        if self.rotation_enabled():
            overdue = self._overdue_rotation_execution(rotation, plane)
            if overdue is not None:
                # active owner の poll loop は秒刻みなので、hard end 後5分の
                # 持続は normal restore 開始を大きく越える。retry は別 pid の
                # 署名として grace をやり直し、試行回数だけ request 単位で引く。
                return Fault("rotation-execute-overdue", overdue,
                             ROTATION_EXECUTE_OVERDUE_GRACE_S,
                             attempt_key=overdue.rsplit(":", 1)[0])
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

    def _trusted_owner_state_path(self, corner: object) -> Path | None:
        """state_dir 直下の固定 owner JSON だけを返す。symlink は信用しない。"""
        if not isinstance(corner, str) or not corner:
            return None
        try:
            path = self._owner_state_file(corner)
        except Exception:
            return None
        if not isinstance(path, Path):
            return None
        if path.parent != self.state_dir or path.is_symlink():
            return None
        return path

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
        path = self._trusted_owner_state_path(corner)
        if path is None:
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

    def _trusted_execution_state_path(self, corner: object) -> Path | None:
        """execution-overdue 検証に使う state_dir 直下の固定 owner JSON。"""
        if not isinstance(corner, str) or not corner:
            return None
        try:
            path = self._execution_state_file(corner)
        except Exception:
            return None
        if not isinstance(path, Path):
            return None
        if path.parent != self.state_dir or path.is_symlink():
            return None
        return path

    @staticmethod
    def _execution_deadline(owner: dict) -> float | None:
        """owner が自分で終えるはずの最も遅い固定期限を epoch 秒で返す。"""
        def numeric(value):
            return (float(value) if type(value) in (int, float)
                    and not isinstance(value, bool) and value >= 0 else None)

        if is_hanjuku(owner.get("game")):
            # Hanjuku intentionally has no fixed session deadline: the active
            # observer waits for game-over or stasis even after the initial
            # retro-style ends_at value.  It must never be read as a strict
            # execution deadline here.
            return None
        hard = numeric(owner.get("hard_ends_at"))
        if hard is not None:
            return hard
        # ``ends_at`` alone is not a universal hard stop: interactive corners may
        # intentionally finish in-flight work after it.  Only retro-style owners
        # that bind ``rotation_runtime_id`` treat it as the strict slot end in
        # their wait loop.  Other owners need an explicit hard end before the
        # watchdog may use the deadline as proof.
        if (not isinstance(owner.get("rotation_runtime_id"), str)
                or not owner.get("rotation_runtime_id")):
            return None
        end = numeric(owner.get("ends_at"))
        if end is not None:
            return end
        raw = owner.get("ends_at")
        if isinstance(raw, str) and 1 <= len(raw) <= 64:
            try:
                parsed = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                return None
            if parsed.tzinfo is not None:
                return parsed.timestamp()
        return None

    @staticmethod
    def _runtime_identity_matches(expected: dict, active: dict) -> bool:
        if not isinstance(expected, dict) or not isinstance(active, dict):
            return False
        if set(expected) != set(RUNTIME_IDENTITY_KEYS):
            return False
        return all(expected.get(key) == active.get(key) for key in RUNTIME_IDENTITY_KEYS)

    def _owner_runtime_is_stable_active(self, owner: dict, plane: dict) -> bool:
        """stable plane が owner の exact runtime をまだ映すかだけを見る。

        ``ready`` でも candidate/previous/retiring が残る間は切替の途中なので、
        execution の停止と切替中の正常待ちを分けるためには使わない。
        """
        if not isinstance(plane, dict) or plane.get("phase") != "ready":
            return False
        if plane.get("candidate") is not None or plane.get("previous") is not None:
            return False
        if plane.get("retiring"):
            return False
        active = plane.get("active")
        if not isinstance(active, dict):
            return False
        game = owner.get("game")
        if not isinstance(game, str) or active.get("game") != game:
            return False
        # ``previous``/``starting``/``restored``/``restore_source`` are lifecycle
        # snapshots of a runtime that is deliberately not the current execute
        # owner.  They use the same four-field proof shape precisely so rollback
        # can restore them, so accepting every ``*_runtime_identity`` key makes
        # an old runtime prove that the overdue current runtime is still active.
        # Keep this as an allowlist rather than a denylist: every current-owner
        # key is written by a reviewed corner module, while newly introduced
        # lifecycle metadata must fail closed until its role is reviewed here.
        current_identity_keys = {
            "runtime_identity",
            "doushi_runtime_identity",
            "jiji_news_runtime_identity",
            "lawsim_runtime_identity",
            "mystery_runtime_identity",
            "new_corner_runtime_identity",
            "puyo_program_runtime_identity",
            "trpg_program_runtime_identity",
            "view_runtime_identity",
            "watch_streak_runtime_identity",
            "weather_runtime_identity",
            "yoso_runtime_identity",
        }
        for key, value in owner.items():
            if (key in current_identity_keys
                    and self._runtime_identity_matches(value, active)):
                return True
        runtime_id = owner.get("rotation_runtime_id")
        return (isinstance(runtime_id, str) and runtime_id
                and active.get("runtime_id") == runtime_id
                and isinstance(game, str) and active.get("game") == game)

    def _overdue_rotation_execution(self, rotation: dict | None, plane: dict) -> str | None:
        """active owner が hard end を越えても終了処理へ入らない実行署名を返す。

        停止対象は exact request・exact pid の heartbeat が生きている reviewed
        rotation service だけに限定する。latch や owner state はここでは書かず、
        process death 後の次 tick が既存の crash-resume を再生する。したがって
        「latch は execute() 退出後にしか書かれない」不変条件を壊さない。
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
        path = self._trusted_execution_state_path(corner)
        if path is None or not path.is_file():
            return None
        try:
            owner = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None
        if not isinstance(owner, dict) or owner.get("rotation_request_id") != request_id:
            return None
        if owner.get("status") not in EXECUTE_OVERDUE_OWNER_STATUSES:
            return None
        deadline = self._execution_deadline(owner)
        if deadline is None or self.clock() <= deadline:
            return None
        if not self._owner_runtime_is_stable_active(owner, plane):
            return None
        return f"{request_id}:{heartbeat_pid}"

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
                ["systemctl", "--user", "stop", unit],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=SYSTEMCTL_STOP_TIMEOUT_S,
                env=env, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return -1
        return done.returncode

    def _restart_switch_fifo_if_still_expired(self, signature: str) -> str:
        """検知時と同じ期限切れ request が残る場合だけ FIFO unit を再起動する。"""
        try:
            with self.store.lock(exclusive=False, blocking=False):
                plane, missing = self.store.canonical.load()
            if missing or _expired_waiting_switch_key(plane, self.clock()) != signature:
                return "refused:proof-lost"
        except GameSwitchBusyError:
            # The wedged shape this rule exists for can be the writer itself:
            # maintain-fifo holds the exclusive lock while its stop/recovery
            # path stops making progress.  Re-prove the exact atomic canonical
            # request without that lock; a phase/request change still refuses
            # the restart, and systemd serialization prevents a second driver.
            fault, _plane = self._lockless_expired_switch_fault()
            if fault is None or fault.signature != signature:
                return "refused:proof-lost"
        except Exception:
            return "refused:proof-lost"
        return f"restart:{self._switch_fifo_restarter()}"

    def _systemctl_restart_switch_fifo(self) -> int:
        """Restore the FIFO timer and restart the reviewed watchdog service.

        The timer restoration is local and quick, while ``maintain-fifo`` may
        legitimately spend a long boundary window driving
        the next queued switch, so the fallback must not run it synchronously
        inside the auto-recovery service's shorter systemd budget.  A no-block
        restart reuses the unit's own unbounded startup budget and systemd's
        one-instance serialization: an already healthy active service cannot be
        duplicated, while a unit wedged past the canonical deadline is stopped
        by systemd's normal stop timeout before the replacement starts.
        """
        env = procs.user_bus_env({"PATH": "/usr/local/bin:/usr/bin:/bin"})
        commands = [
            # Stopping the timer leaves this fallback as the only remaining
            # watchdog: after one successful service restart there would be no
            # recurring driver for later switches.  ``enable --now`` is
            # idempotent for the already-enabled healthy case and restores both
            # the boot linkage and the current active state for the stopped case.
            (["systemctl", "--user", "enable", "--now", GAME_SWITCH_FIFO_TIMER],
             SYSTEMCTL_NO_BLOCK_TIMEOUT_S),
            (["systemctl", "--user", "--no-block", "restart", GAME_SWITCH_FIFO_SERVICE],
             SYSTEMCTL_NO_BLOCK_TIMEOUT_S),
        ]
        first_failure = None
        for command, timeout in commands:
            try:
                done = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=timeout,
                    env=env, check=False)
            except (OSError, subprocess.TimeoutExpired):
                if first_failure is None:
                    first_failure = -1
                continue
            if done.returncode != 0 and first_failure is None:
                first_failure = done.returncode
        return first_failure or 0

    def _stop_overdue_rotation(self, signature: str) -> str:
        """同じ overdue 証明が残っているときだけ rotation service を止める。

        owner state や latch には触れない。stop された execute は latch を書かずに
        死ぬため、次の timer tick は write-ahead reservation と非終端 owner から
        通常の crash-resume へ入る。これが二重駆動を避ける境界である。
        """
        try:
            with self.store.lock(exclusive=False, blocking=False):
                plane, missing = self.store.canonical.load()
        except Exception:
            return "refused:proof-lost"
        if missing:
            return "refused:proof-lost"
        rotation = _read(self.state_dir / "corner_rotation.json")
        if self._overdue_rotation_execution(rotation, plane) != signature:
            return "refused:proof-lost"
        try:
            pid = int(signature.rsplit(":", 1)[1])
        except (IndexError, ValueError):
            return "refused:proof-lost"
        unit = self._rotation_unit_name(pid)
        if unit is None:
            return "refused:unit-unproven"
        # systemctl stop は完了まで待つ。stop job の実行前にもう一度 cgroup を
        # 照合し、検知後に別の手動プロセスへ pid が入れ替わったものを止めない。
        if self._rotation_unit_name(pid) != unit:
            return "refused:unit-unproven"
        try:
            with self.store.lock(exclusive=False, blocking=False):
                plane, missing = self.store.canonical.load()
        except Exception:
            return "refused:proof-lost"
        rotation = _read(self.state_dir / "corner_rotation.json")
        if missing or self._overdue_rotation_execution(rotation, plane) != signature:
            return "refused:proof-lost"
        return f"stop:{self._rotation_unit_stopper(unit)}"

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
        pending = rotation.get("pending") if isinstance(rotation, dict) else None
        corner = pending.get("corner") if isinstance(pending, dict) else None
        owner_path = self._trusted_owner_state_path(corner)
        if owner_path is None:
            return "refused:proof-lost"

        # owner の初回作成とこの停止を同じ flock で直列化する。lock をこちらが
        # 持つ間は起動側が owner state を書けない。systemctl stop は完了まで待つ
        # ため、lock を外す前に対象プロセスと残った child は systemd が畳んでいる。
        # こちらが落ちれば kernel が lock を外すが、既に登録された stop job は
        # systemd 側で続き、rotation が永久停止状態で残ることはない。
        from .corner_ownership import owner_start_lock, write_prestart_cancel
        with owner_start_lock(owner_path) as start_exclusive:
            if not start_exclusive:
                return "refused:owner-lock-busy"
            rotation = _read(self.state_dir / "corner_rotation.json")
            if self._unowned_rotation_prestart(rotation) != signature:
                return "refused:proof-lost"
            if self._rotation_unit_name(pid) != unit:
                return "refused:unit-unproven"
            # stop job が復旧プロセスより長生きしても、詰まりが解けた execution は
            # owner を書く直前にこの cancellation を見て中止する。request は同じ
            # ままでも retry は別 pid なので、後続の正常起動を中止しない。
            try:
                write_prestart_cancel(
                    owner_path, signature.rsplit(":", 1)[0], pid, self.clock())
            except Exception:
                return "refused:cancel-unwritten"
            return f"stop:{self._rotation_unit_stopper(unit)}"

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
        if fault.rule == "rotation-execute-overdue":
            return self._stop_overdue_rotation(fault.signature), False
        if fault.rule == "dead-runtime":
            result = self.coordinator.recover(timeout_s=150.0, expected_snapshot=plane)
            return f"{result.status}:{result.error_code or 'ok'}", False
        if fault.rule == "switch-fifo-expired":
            # Restarting the unit is a restart of the same maintain-fifo path,
            # not a phase override or ledger edit.  systemd decides whether the
            # old unit must first be stopped, so no second driver is created.
            return self._restart_switch_fifo_if_still_expired(fault.signature), False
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
        # 上限に達した後でも、別プロセスの起動 grace や backoff が残る間は
        # 投票を出さない。新しい実行世代が正常に owner を作る時間を奪わない。
        if (now - since < fault.grace
                or (record["attempts"] < ATTEMPT_LIMIT
                    and now < record["next_attempt_at"])):
            save()
            return {**base, "status": "waiting"}
        if record["attempts"] >= ATTEMPT_LIMIT:
            answer = self._ask_viewers(fault, record, now, save, polls)
            if answer != "retry":
                save()
                return {**base, "status": "polling" if answer == "polling" else "exhausted",
                        "last_result": record["last_result"]}
            record.update(attempts=ATTEMPT_LIMIT - 1, next_attempt_at=now)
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
    execution_state_file = make_execution_state_file_resolver(
        catalog, lambda spec: make_corner_adapter(g, spec))

    worker = AutoRecovery(g.state_dir, root, args.soren_root, _coordinator(g),
                          rotation_enabled=lambda: rotation_enabled(g),
                          owner_state_file=owner_state_file,
                          execution_state_file=execution_state_file,
                          poll_client=lambda: configured_poll_client(g)[0])
    follow(worker.tick, report=lambda result: print(
        json.dumps(result, sort_keys=True), flush=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
