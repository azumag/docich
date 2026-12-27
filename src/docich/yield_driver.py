"""ADR 0009 段階 4: broadcast_yield 状態の docich 側ドライバ。

soviet_now の `broadcast_yield_control.sh`（soviet_now#1078）を呼んで
yield 状態を activate/deactivate する薄い実行レイヤー。状態ファイル
（tmp/state/broadcast_yield.json）は soviet_now ランタイムの再起動を
跨いで残るため、yield 中に sorengame が再起動しても抑制状態は継承される
（ADR 0009 §4 の不変条件「配信面・X11 フォーカスを奪わない」の土台）。

不変条件:
- すべての失敗は例外にせず監査用に結果オブジェクトで返す（best-effort）。
  rotation の tick や state machine を止めてはいけない。
- 既定 OFF。decide_corner_yield が legacy を返す限り、このドライバは
  どの経路からも呼ばれない。
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

# soviet_now 側 control script の既定パス（同一 VM 運用）。
# テストでは YIELD_CONTROL_SCRIPT 環境変数または引数で差し替える。
DEFAULT_CONTROL_SCRIPT = os.environ.get(
    "SOREN_YIELD_CONTROL_SCRIPT",
    "/home/ubuntu/soren/broadcast_yield_control.sh",
)
DEFAULT_ACTIVATE_TTL_S = 6 * 3600
RENEW_LEAD_S = 3600


@dataclass(frozen=True)
class YieldDriveResult:
    ok: bool
    action: str
    detail: str = ""


def _run_control(args: list[str], *, script: str, timeout_s: float = 15.0) -> YieldDriveResult:
    action = args[0] if args else "?"
    env = os.environ.copy()
    if not env.get("DISPLAY"):
        env["DISPLAY"] = env.get("DOCICH_DISPLAY") or ":99"
    try:
        proc = subprocess.run(
            ["bash", script, *args],
            capture_output=True, text=True, timeout=timeout_s, env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return YieldDriveResult(ok=False, action=action, detail=f"{type(exc).__name__}")
    if proc.returncode != 0:
        return YieldDriveResult(ok=False, action=action, detail=(proc.stderr or "")[-200:])
    return YieldDriveResult(ok=True, action=action, detail=(proc.stdout or "").strip()[-200:])


def activate_yield(corner: str, *, ttl_s: int = DEFAULT_ACTIVATE_TTL_S,
                   pip_mode: str | None = None, pip_rect: str | None = None,
                   game: str | None = None,
                   script: str | None = None) -> YieldDriveResult:
    """yield 状態へ移行する（冪等: 既に活性なら状態が上書きされるだけ）。

    pip_mode/pip_rect は soviet_now#1081 の control script 第4/第5引数に
    対応し、``show`` かつ矩形があるときだけ引き渡す。hidden（既定）では
    引数自体を付けず、状態ファイルに pip キーは載らない（fail-closed）。

    game はコーナー id と切替 target がずれるコーナー（meriken -> soren91）
    の drain/stop スキップ照合用に control script 第6引数へ渡す。位置引数の
    ため、game を渡すときは pip_mode/pip_rect を明示値（hidden/""）で埋める。
    旧 control script は第6引数を無視して game キーを残さず、activate 自体は
    成功する。その混在期の欠損は reconcile 側が set_yield_state_game で
    軽量に補正する（毎 tick activate し直さない）。
    """
    if not isinstance(corner, str) or not corner:
        return YieldDriveResult(ok=False, action="activate", detail="corner empty")
    args = ["activate", corner, str(int(ttl_s))]
    show = pip_mode == "show" and isinstance(pip_rect, str) and pip_rect
    if show or (isinstance(game, str) and game):
        args.extend(["show" if show else "hidden", pip_rect if show else ""])
        if isinstance(game, str) and game:
            args.append(game)
    return _run_control(args, script=script or DEFAULT_CONTROL_SCRIPT)


def deactivate_yield(*, script: str | None = None) -> YieldDriveResult:
    """yield 状態を解除する。既に無くても成功扱い（冪等）。"""
    return _run_control(["deactivate"], script=script or DEFAULT_CONTROL_SCRIPT)


def renew_yield(corner: str, *, ttl_s: int = DEFAULT_ACTIVATE_TTL_S,
                script: str | None = None) -> YieldDriveResult:
    """active yield の TTL だけを更新する。corner/TTL が不正なら呼ばない。"""
    if not isinstance(corner, str) or not corner:
        return YieldDriveResult(ok=False, action="renew", detail="corner empty")
    if int(ttl_s) <= 0:
        return YieldDriveResult(ok=False, action="renew", detail="invalid ttl")
    control_script = script or DEFAULT_CONTROL_SCRIPT
    result = _run_control(
        ["renew", corner, str(int(ttl_s))],
        script=control_script,
    )
    if result.ok or "Usage:" not in result.detail:
        return result
    # Rolling deploy: an older soviet_now control script does not know the
    # ``renew`` subcommand yet.  Falling back to ``activate`` here would
    # re-run PiP control (and cancel predictions) every rotation tick, which
    # looks like the PiP mode restarting.  Extend only the existing active
    # state's TTL atomically instead, preserving corner/pip fields.
    return _extend_active_yield_state(corner, int(ttl_s), control_script)


def _active_state_update(corner: str, script: str, action: str,
                         mutate, *, state_file: str | None = None
                         ) -> YieldDriveResult:
    """active yield state を lockfile 直列化で読み・検証・原子的に書き戻す。

    ``mutate`` は検証済みの state dict を受け取り、書き戻す場合は変更して
    ``(True, detail)``、書き戻さない場合は ``(False, detail)`` を返す。
    """
    # docich#7599: 未設定時の既定は read_yield_state() と同じく script 基準ではなく
    # 本番配置基準の絶対パス。相対指定だけ script の隣へ解決する。
    path = Path(
        state_file
        or os.environ.get(
            "BROADCAST_YIELD_STATE_FILE",
            "/home/ubuntu/soren/tmp/state/broadcast_yield.json",
        )
    )
    if not path.is_absolute():
        path = Path(script).resolve().parent / path
    # read〜replace の間に deactivate/activate が割り込むと、削除済みの yield を
    # 6時間 TTL で蘇生してしまう。docich 側の経路同士は state 隣の lockfile で
    # 直列化する（broadcast_yield_control.sh 側の対応は soviet_now 側の残件）。
    lock_path = path.with_name(path.name + ".lock")
    try:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return YieldDriveResult(ok=False, action=action, detail="state lock unavailable")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return YieldDriveResult(ok=False, action=action, detail="state unavailable")
        if (not isinstance(state, dict)
                or state.get("active") is not True
                or state.get("corner") != corner):
            return YieldDriveResult(ok=False, action=action, detail="state mismatch")
        # read_yield_state() と同じ fail-closed 検証: 既存 expires_at が
        # 欠損・非数値・非有限・非正・期限切れなら、activate の副作用を飛ばした
        # 蘇生を拒否する。
        expires = state.get("expires_at")
        if (type(expires) not in (int, float) or not math.isfinite(expires)
                or expires <= 0 or time.time() > expires):
            return YieldDriveResult(ok=False, action=action, detail="state expired")
        should_write, detail = mutate(state)
        if not should_write:
            return YieldDriveResult(ok=True, action=action, detail=detail)
        try:
            fd, temporary = tempfile.mkstemp(
                prefix=path.name, dir=str(path.parent),
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(state, handle, ensure_ascii=False)
                os.replace(temporary, path)
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
        except OSError:
            return YieldDriveResult(ok=False, action=action, detail="state write failed")
        return YieldDriveResult(ok=True, action=action, detail=detail)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(lock_fd)


def _extend_active_yield_state(corner: str, ttl_s: int,
                               script: str) -> YieldDriveResult:
    def mutate(state: dict):
        state["expires_at"] = int(time.time()) + ttl_s
        return True, "ttl extended"

    return _active_state_update(corner, script, "renew", mutate)


def set_yield_state_game(corner: str, game: str, *,
                         script: str | None = None,
                         state_file: str | None = None) -> YieldDriveResult:
    """active yield 状態の ``game`` キーだけを原子的に補正する。

    control script を経由しないため Twitch 予想キャンセルや
    ``pip_control.mjs ensure`` が走らない。旧 control script が ``game``
    キーを残さない状態（ローリングデプロイの混在）や、recovery が書いた
    欠損を毎 tick の activate なしに直すための軽量パス。
    """
    if not isinstance(game, str) or not game:
        return YieldDriveResult(ok=False, action="patch", detail="game empty")

    def mutate(state: dict):
        if state.get("game") == game:
            return False, "game already set"
        state["game"] = game
        return True, "game patched"

    return _active_state_update(
        corner, script or DEFAULT_CONTROL_SCRIPT, "patch", mutate,
        state_file=state_file)


def yield_renewal_due(state: dict, *, ttl_s: int = DEFAULT_ACTIVATE_TTL_S,
                      now: float | None = None) -> bool:
    """active yield が renewal 窓へ入ったかを返す。

    lead は ``RENEW_LEAD_S`` と TTL の半分の小さい方に固定する。状態へ記録
    された ``since`` から実測 TTL を逆算すると、過去の短い activate が残
    した state を長い既定 TTL で更新し続ける経路でも renewal 窓がずれる
    ため、ここでは呼び出し側の TTL だけを使う。
    """
    if not isinstance(state, dict):
        return False
    expires = state.get("expires_at")
    if type(expires) not in (int, float) or not math.isfinite(expires) or expires <= 0:
        return False
    now_ts = time.time() if now is None else float(now)
    lead = min(RENEW_LEAD_S, max(0.0, float(ttl_s)) / 2.0)
    return (expires - now_ts) <= lead


def read_yield_state(*, state_file: str | None = None) -> dict:
    """活性な yield 状態を返す。非活性・期限切れ・読めない場合は空 dict。

    #7525: ``expires_at`` の欠損・非数値・NaN/Infinity は fail-closed で
    非活性に倒す。破損した状態ファイルが期限判定をすり抜けて恒久的に
    活性扱いされることを防ぐ（bool は int のサブクラスなので厳密な型
    比較で除外する）。
    """
    path = state_file or os.environ.get(
        "BROADCAST_YIELD_STATE_FILE", "/home/ubuntu/soren/tmp/state/broadcast_yield.json"
    )
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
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


def yield_active(*, state_file: str | None = None) -> bool:
    """現在 yield が活性かどうか。ファイルが読めなければ非活性（fail-closed ではなく
    fail-open-to-normal: 不定なファイルを理由に抑制が残り続けない）。"""
    return bool(read_yield_state(state_file=state_file))
