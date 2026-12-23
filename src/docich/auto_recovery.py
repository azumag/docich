"""無人の定型復旧。owner が席を外していても、検証済みの復旧だけを自動で実行する。

毎分の ``docich-auto-recovery.timer`` から1回ずつ呼ばれる。1 tick で実行する操作は
最大1つ。どの操作も既存の fail-closed な復旧経路をそのまま使い、ここでは「いつ・
何回まで試すか」だけを決める。

- 同じ異常が ``grace`` 秒続いたときだけ動く(通常の切替途中には触れない)。
- 同じ異常への試行は ``BACKOFF`` の回数まで。使い切ったら人の判断に残す。
- 進行中の試合を終わらせる操作(round recovery、``ready`` での recover、半熟の
  runtime 復旧)は対象外。証拠が足りないラッチを強制解除しない。
- owner が ``stop`` で止めた状態と、lifecycle 以外が置いた pause は尊重する。
- ``<state_dir>/auto_recovery.disabled`` があれば何もしない(緊急停止)。
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Callable

from .game_switch import GameSwitchStore, atomic_write_json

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
# recover_soren_yield.py の「この corner は対象外」。再試行しても変わらない。
YIELD_NOT_APPLICABLE = frozenset({81, 82, 83})


@dataclass(frozen=True)
class Fault:
    rule: str
    signature: str
    grace: float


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
                 run_script=None, release_pause=None):
        self.state_dir = Path(state_dir)
        self.repo_root = Path(repo_root)
        self.soren_root = Path(soren_root)
        self.coordinator = coordinator
        self.rotation_enabled = rotation_enabled
        self.clock = clock
        self.store = GameSwitchStore(self.state_dir)
        self._run_script = run_script or self._bash
        self._release_pause = release_pause or self._release_orphan_pause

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
        if phase not in {"idle", "ready"}:
            return None  # 切替中は maintain-fifo が担当する。
        rotation = _read(self.state_dir / "corner_rotation.json") or {}
        if rotation.get("status") == "recovery_required" and self.rotation_enabled():
            slot = rotation.get("pending") or rotation.get("manual_pending") or {}
            return Fault("rotation-latch", str(slot.get("request_id")), 600.0)
        active = plane.get("active") or {}
        if phase == "ready" and active.get("game") != BASE_GAME:
            ack = _read(self.soren_root / "tmp/state/game_lifecycle/ack.json") or {}
            if ack.get("status") == "stopped":
                return Fault("yield-unpark",
                             f"{active.get('runtime_id')}:{ack.get('request_id')}", 300.0)
        return None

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
        if fault.rule == "rotation-latch":
            return f"exit:{self._run_script('recover_corner_rotation.sh')}", False
        code = self._run_script("recover_soren_yield.sh")
        return f"exit:{code}", code in YIELD_NOT_APPLICABLE

    def tick(self) -> dict:
        if (self.state_dir / DISABLE_FILE).exists():
            return {"status": "disabled"}
        path = self.state_dir / STATE_FILE
        fault, plane = self.detect()
        now = self.clock()
        saved = _read(path) or {}
        records = saved.get("records")
        records = records if isinstance(records, dict) else {}
        key = f"{fault.rule}|{fault.signature}" if fault else None
        since = saved.get("since")
        if saved.get("current", "") != key or not isinstance(since, (int, float)) or since > now:
            since = now
        if fault is None and now - since >= HEALTHY_RESET_S:
            records = {}

        def save():
            atomic_write_json(path, {"current": key, "since": since, "records": records})

        if fault is None:
            save()
            return {"status": "healthy"}
        record = records.setdefault(
            key, {"attempts": 0, "next_attempt_at": 0.0, "last_result": None})
        base = {"rule": fault.rule, "attempts": record["attempts"]}
        if record["attempts"] >= ATTEMPT_LIMIT:
            save()
            return {**base, "status": "exhausted", "last_result": record["last_result"]}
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
            record["attempts"] = ATTEMPT_LIMIT
        record["last_result"] = outcome
        save()
        return {"status": "attempted", "rule": fault.rule, "attempts": attempt,
                "last_result": outcome}


def main(argv=None) -> int:
    from .cli import _coordinator
    from .config import load_global
    from .corner_catalog import rotation_enabled
    from .game_switch import GameSwitchBusyError

    parser = argparse.ArgumentParser(prog="docich-auto-recovery")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--soren-root", type=Path, default=Path("/home/ubuntu/soren"))
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    g = load_global(root, args.config)
    worker = AutoRecovery(g.state_dir, root, args.soren_root, _coordinator(g),
                          rotation_enabled=lambda: rotation_enabled(g))
    try:
        result = worker.tick()
    except GameSwitchBusyError:
        result = {"status": "busy"}
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
