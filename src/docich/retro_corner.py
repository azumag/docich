"""Meriken AI retro-game program slot (daily, hourly lottery, or rolling rotation).

The corner owns scheduling/orchestration state only. All game lifecycle changes
still go through GameSwitchCoordinator, preserving transactional switching,
round-boundary waits, rollback, and canonical state contracts.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import inspect
import json
import os
import random
import shutil
import sys
import time
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import game_switch as _game_switch
from .adapters import make_coordinator_adapter
from .config import ConfigError, GlobalConfig, load_game, load_global
from .hanjuku_family import ORIGINAL, SPEEDRUN, is_hanjuku, is_original, module, name_of
from .game_switch import (
    DEFAULT_REQUEST_TIMEOUT_S,
    ERROR_QUIESCE_FAILED,
    ERROR_RECOVERY_REQUIRED,
    ERROR_ROLLBACK_FAILED,
    ERROR_TIMEOUT,
    GameSwitchBusyError,
    GameSwitchCoordinator,
    GameSwitchStore,
    RuntimeSpec,
    StateCorruptError,
    TERMINAL_RECEIPT_STATUSES,
    SWITCH_MIN_START_BUDGET_S,
    _request_payload_hash,
    atomic_write_json,
    new_request_id,
    validate_request_id,
)
from .naming import (
    NameValidationError,
    runtime_id_generation,
    validate_game_name,
    validate_runtime_id,
)
from .trading.soren_output import enqueue_chat

STATE_SCHEMA_VERSION = 1
STATE_FILE = "retro_corner.json"
LOCK_FILE = "locks/retro-corner.lock"
TICK_GUARD_FILE = "locks/retro-corner-tick.lock"
TERMINAL_STATUSES = {"completed", "interrupted", "failed"}
# Every fixed switch error code game_switch can record. ``start_failure_code``
# only ever stores one of these, never a free-form receipt string.
SWITCH_ERROR_CODES = frozenset(
    value for name, value in vars(_game_switch).items()
    if name.startswith("ERROR_") and isinstance(value, str)
)


def _start_failure_code(receipt: object) -> str | None:
    """Why a terminal start never made the corner active, from its receipt."""
    result = receipt.get("result") if isinstance(receipt, dict) else None
    code = result.get("error_code") if isinstance(result, dict) else None
    return code if isinstance(code, str) and code in SWITCH_ERROR_CODES else None

# 抽選モード: 各時の抽選は lottery_minute から この分数の間に届いた最初の tick だけが行う
# (毎分 tick の取りこぼしに耐えつつ、遅すぎる抽選で次の正時に食い込ませない)。
LOTTERY_DRAW_WINDOW_MINUTES = 10
# 抽選コーナーは次の正時の前に必ず終わらせる (毎正時に始まる固定枠のコーナーを塞がない)。
LOTTERY_LATEST_END_MINUTE = 55
# rolling rotation も、設定された固定時刻コーナーへ枠を返すために同じ
# 5分の引き継ぎ余白を確保する。
ROTATION_FIXED_SLOT_BUFFER_MINUTES = 5
# rolling rotation が先読みする、program lock を使う固定時刻コーナー。
FIXED_CORNER_SECTIONS = ("paper_corner", "soren91_corner", "nethack_corner")
# starting のまま残った (tick が落ちた) 状態を割り込み扱いにするまでの猶予。
STARTING_STALE_MINUTES = 10
# active slot中のゲーム専用agent監視間隔。共通配信基盤やゲーム本体は触らない。
AGENT_REPAIR_POLL_SECONDS = 30.0
PENDING_SWITCH_STATUSES = {"queued", "in_progress", "busy"}
# 死んだruntimeの正規復旧 (recover-runtime) が game window の再作成と
# readiness に使う上限。通常の switch より短くし、operatorの対話操作を
# 待たせ続けない。
RECOVER_RUNTIME_DEADLINE_S = 180.0
# restore失敗の固定operator再実行 (Case B) の上限。corner-rotation-operator
# workflow の job timeout (10分) 内に step2/3 を残すため、自然restoreの
# 600sより短くする。時間切れは rollback して failed のまま残り、再実行できる。
RESTORE_RECOVERY_TIMEOUT_S = 420.0
# released owner の記録済み restore request を終端へ運ぶ再送の上限 (#6029)。
# auto_restore と同じ 3 回・5/15/45 分 backoff。request ごとに durable。
RELEASED_RESTORE_RESUME_ATTEMPT_LIMIT = 3
RELEASED_RESTORE_RESUME_BACKOFF_SECONDS = (300.0, 900.0, 2700.0)


class RetroCornerError(RuntimeError):
    """User-facing failure in the daily retro corner."""


class RetroCornerTransitionError(RetroCornerError):
    """A coordinator transition failed with a machine-readable error code."""

    def __init__(self, message: str, *, error_code: str | None = None):
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True)
class RetroCornerConfig:
    enabled: bool = False
    require_program_boundary: bool = False
    start_hour: int = 19
    duration_minutes: int = 30
    timezone: str = "Asia/Tokyo"
    games: list[str] = field(default_factory=lambda: ["gnurobots"])
    improve_agents: str = ""
    improve_matches: int = 2
    improve_margin_pct: float = 10.0
    daily_each_game: bool = False
    randomize_start: bool = False
    start_window_minutes: int = 30
    target_matches: int = 3
    # mode="lottery": 固定枠を持たず、毎時 lottery_minute 分に確率 lottery_probability で
    # 発火を抽選し、当たれば遊べるゲームを無作為に選んで target_matches 試合 (上限
    # duration_minutes) 遊んで元のゲームへ戻る。他コーナーが進行中/待機中なら抽選を取りやめる。
    mode: str = "daily"
    lottery_probability: float = 0.3
    lottery_minute: int = 5
    lottery_wait_minutes: int = 10
    lottery_avoid_repeat: bool = True
    # mode="rotation": 24時間を登録ゲーム数で割った間隔で発火し、直近24時間に
    # 選ばれたゲームを候補から外す。登録ゲーム数が変わっても実効間隔を再計算する。
    rotation_period_hours: float = 24.0
    rotation_wait_minutes: int = 10


@dataclass(frozen=True)
class CornerResult:
    status: str
    game: str | None = None
    previous_game: str | None = None
    detail: str | None = None


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _safe_detail(value: BaseException | str) -> str:
    return str(value).replace("\n", " ")[:240]


def _raw_config(g: GlobalConfig) -> dict:
    if not g.config_path.is_file():
        return {}
    try:
        with g.config_path.open("rb") as stream:
            raw = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RetroCornerError(f"retro corner設定を読み込めません: {_safe_detail(exc)}") from exc
    if not isinstance(raw, dict):
        raise RetroCornerError("retro corner設定のrootはtableである必要があります")
    return raw


def _month_audit(game):
    """The issue filer of the game that ended; each has its own on/off setting."""
    if is_original(game):
        from .hanjuku import month_audit
        return month_audit
    return module(game, 'hanjuku.month_audit')


def load_retro_corner_config(g: GlobalConfig) -> RetroCornerConfig:
    raw = _raw_config(g).get("retro_corner", {})
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise RetroCornerError("[retro_corner] はtableである必要があります")

    from .corner_catalog import rotation_enabled, load_catalog
    rotation_has_nethack = False
    if rotation_enabled(g):
        raw = dict(raw)
        # manual_only rows (hanjuku-hero) are started per corner by GameCornerAdapter,
        # which narrows ``games`` to the corner's own game; they must not join the
        # shared lottery list or change its slot interval.
        rotation_games = []
        for corner in load_catalog(g):
            if corner.manual_only:
                continue
            if corner.adapter == "game":
                rotation_games.append(corner.game)
            elif corner.adapter == "text_game":
                rotation_games.extend(corner.games)
        raw["games"] = rotation_games or ["gnurobots"]
        rotation_has_nethack = any(c.game == "nethack" for c in load_catalog(g))

    cfg = RetroCornerConfig(
        enabled=raw.get("enabled", False),
        require_program_boundary=raw.get("require_program_boundary", False),
        start_hour=raw.get("start_hour", 19),
        duration_minutes=raw.get("duration_minutes", 30),
        timezone=raw.get("timezone", "Asia/Tokyo"),
        games=raw.get("games", ["gnurobots"]),
        improve_agents=raw.get("improve_agents", ""),
        improve_matches=raw.get("improve_matches", 2),
        improve_margin_pct=raw.get("improve_margin_pct", 10.0),
        daily_each_game=raw.get("daily_each_game", False),
        randomize_start=raw.get("randomize_start", False),
        start_window_minutes=raw.get("start_window_minutes", 30),
        target_matches=raw.get("target_matches", 3),
        mode=raw.get("mode", "daily"),
        lottery_probability=raw.get("lottery_probability", 0.3),
        lottery_minute=raw.get("lottery_minute", 5),
        lottery_wait_minutes=raw.get("lottery_wait_minutes", 10),
        lottery_avoid_repeat=raw.get("lottery_avoid_repeat", True),
        rotation_period_hours=raw.get("rotation_period_hours", 24.0),
        rotation_wait_minutes=raw.get(
            "rotation_wait_minutes", raw.get("lottery_wait_minutes", 10)
        ),
    )
    for key in ("daily_each_game", "randomize_start", "lottery_avoid_repeat"):
        if type(getattr(cfg, key)) is not bool:
            raise RetroCornerError(f"{key} must be boolean")
    if cfg.mode not in ("daily", "lottery", "rotation"):
        raise RetroCornerError('retro_corner.mode must be "daily", "lottery", or "rotation"')
    if (
        isinstance(cfg.lottery_probability, bool)
        or not isinstance(cfg.lottery_probability, (int, float))
        or not 0 < float(cfg.lottery_probability) <= 1
    ):
        raise RetroCornerError("lottery_probability must be a number in (0, 1]")
    if type(cfg.lottery_minute) is not int or not 0 <= cfg.lottery_minute <= 50:
        raise RetroCornerError("lottery_minute must be 0-50")
    if type(cfg.lottery_wait_minutes) is not int or not 0 <= cfg.lottery_wait_minutes <= 30:
        raise RetroCornerError("lottery_wait_minutes must be 0-30")
    if (
        isinstance(cfg.rotation_period_hours, bool)
        or not isinstance(cfg.rotation_period_hours, (int, float))
        or not 1 <= float(cfg.rotation_period_hours) <= 168
    ):
        raise RetroCornerError("rotation_period_hours must be a number in [1, 168]")
    if type(cfg.rotation_wait_minutes) is not int or not 0 <= cfg.rotation_wait_minutes <= 30:
        raise RetroCornerError("rotation_wait_minutes must be 0-30")
    if type(cfg.start_window_minutes) is not int or not 1 <= cfg.start_window_minutes <= 1440:
        raise RetroCornerError("start_window_minutes must be 1-1440")
    if type(cfg.target_matches) is not int or not 1 <= cfg.target_matches <= 100:
        raise RetroCornerError("target_matches must be 1-100")
    if type(cfg.require_program_boundary) is not bool:
        raise RetroCornerError("require_program_boundary must be boolean")
    if type(cfg.enabled) is not bool:
        raise RetroCornerError("retro_corner.enabled はtrue/falseである必要があります")
    if type(cfg.start_hour) is not int or not 0 <= cfg.start_hour <= 23:
        raise RetroCornerError("retro_corner.start_hour は0-23の整数である必要があります")
    if type(cfg.duration_minutes) is not int or not 1 <= cfg.duration_minutes <= 720:
        raise RetroCornerError("retro_corner.duration_minutes は1-720の整数である必要があります")
    if (
        cfg.mode == "lottery"
        and cfg.lottery_minute + cfg.lottery_wait_minutes + cfg.duration_minutes > LOTTERY_LATEST_END_MINUTE
    ):
        # 最悪でも「抽選 → 境界待ち上限 → 上限時間」で次の正時の前に終わる。
        raise RetroCornerError(
            "lottery mode: lottery_minute + lottery_wait_minutes + duration_minutes must be <= "
            f"{LOTTERY_LATEST_END_MINUTE} so a drawn corner ends before the next hour "
            "(fixed-slot corners start on the hour)"
        )
    if not isinstance(cfg.timezone, str) or not cfg.timezone.strip():
        raise RetroCornerError("retro_corner.timezone はIANA timezone文字列である必要があります")
    try:
        ZoneInfo(cfg.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise RetroCornerError(f"retro_corner.timezone が不正です: {cfg.timezone!r}") from exc
    if (
        not isinstance(cfg.games, list)
        or not cfg.games
        or not all(isinstance(name, str) for name in cfg.games)
    ):
        raise RetroCornerError("retro_corner.games は空でないゲーム名リストである必要があります")
    nethack_corner = _raw_config(g).get("nethack_corner")
    if (
        cfg.mode == "rotation"
        and ("nethack" in cfg.games or rotation_has_nethack)
        and isinstance(nethack_corner, dict)
        and nethack_corner.get("enabled") is True
    ):
        raise RetroCornerError(
            "rotation modeでNetHackを登録する場合、専用の[nethack_corner]は無効にしてください"
        )
    if not isinstance(cfg.improve_agents, str):
        raise RetroCornerError("retro_corner.improve_agents は文字列である必要があります")
    if type(cfg.improve_matches) is not int or not 1 <= cfg.improve_matches <= 10:
        raise RetroCornerError("retro_corner.improve_matches は1-10の整数である必要があります")
    if (
        isinstance(cfg.improve_margin_pct, bool)
        or not isinstance(cfg.improve_margin_pct, (int, float))
        or not 0 <= float(cfg.improve_margin_pct) <= 100
    ):
        raise RetroCornerError("retro_corner.improve_margin_pct は0-100の数値である必要があります")
    try:
        games = [validate_game_name(name) for name in cfg.games]
    except NameValidationError as exc:
        raise RetroCornerError(f"retro_corner.games に不正なゲーム名があります: {exc}") from exc
    if len(games) != len(set(games)):
        raise RetroCornerError("retro_corner.games に重複があります")
    return RetroCornerConfig(
        enabled=cfg.enabled,
        require_program_boundary=cfg.require_program_boundary,
        start_hour=cfg.start_hour,
        duration_minutes=cfg.duration_minutes,
        timezone=cfg.timezone,
        games=games,
        improve_agents=cfg.improve_agents,
        improve_matches=cfg.improve_matches,
        improve_margin_pct=float(cfg.improve_margin_pct),
        daily_each_game=cfg.daily_each_game,
        randomize_start=cfg.randomize_start,
        start_window_minutes=cfg.start_window_minutes,
        target_matches=cfg.target_matches,
        mode=cfg.mode,
        lottery_probability=float(cfg.lottery_probability),
        lottery_minute=cfg.lottery_minute,
        lottery_wait_minutes=cfg.lottery_wait_minutes,
        lottery_avoid_repeat=cfg.lottery_avoid_repeat,
        rotation_period_hours=float(cfg.rotation_period_hours),
        rotation_wait_minutes=cfg.rotation_wait_minutes,
    )


def select_game(games: list[str], local_date: dt.date) -> str:
    if not games:
        raise RetroCornerError("retro corner対象ゲームがありません")
    return games[local_date.toordinal() % len(games)]


def scheduled_start(cfg: RetroCornerConfig, game: str, day: dt.date) -> dt.datetime:
    """Stable across interpreter restarts; never schedules beyond the local day."""
    start = dt.datetime.combine(day, dt.time(cfg.start_hour), ZoneInfo(cfg.timezone))
    seconds = min(cfg.start_window_minutes * 60, (24 - cfg.start_hour) * 3600)
    offset = random.Random(f"{day.isoformat()}|{game}").randrange(seconds) if cfg.randomize_start else 0
    return start + dt.timedelta(seconds=offset)


def corner_intro(g: GlobalConfig, game_name: str) -> str:
    """開始時チャット投稿用のゲーム説明文。toml [corner] intro、無ければ定型文。"""
    try:
        game = load_game(g, game_name)
    except Exception:
        return f"{game_name}をお送りします。"
    raw = game.raw.get("corner", {}) if isinstance(game.raw, dict) else {}
    if isinstance(raw, dict) and isinstance(raw.get("intro"), str) and raw["intro"].strip():
        return raw["intro"].strip()
    return f"{game.title}をお送りします。"


def corner_heading(g: GlobalConfig, game_name: str) -> str:
    """開始時投稿のコーナー種別。browser gameをtext gameと誤記しない。"""
    if is_hanjuku(game_name):
        return "半熟英雄コーナーです。"
    try:
        game = load_game(g, game_name)
    except Exception:
        return "ゲームコーナーです。"
    if game.adapter == "browser":
        return "ブラウザゲームコーナーです。"
    return "テキストベースゲームコーナーです。"


def corner_public_url(g: GlobalConfig, game_name: str) -> str | None:
    """公開browser gameのURL。視聴者が同じ画面へ行ける場合だけ返す。"""
    try:
        game = load_game(g, game_name)
    except Exception:
        return None
    if game.adapter != "browser":
        return None
    raw = game.raw.get("browser", {}) if isinstance(game.raw, dict) else {}
    if not isinstance(raw, dict):
        return None
    url = raw.get("url")
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        return url
    return None


def describe_strategy_change(state_dir, game_name: str) -> str:
    """ゲーム固有の前回履歴を今回の開始案内向けに短く説明する。"""
    if is_hanjuku(game_name):
        return module(game_name, "hanjuku_history").describe_latest_run(Path(state_dir))

    if game_name == "ninvaders":
        from .ninvaders.store import PolicyStore

        current = PolicyStore(Path(state_dir) / "resolver" / "ninvaders").current()
        if current.get("origin") == "promoted":
            return "評価を通過した改善ポリシーでお送りします。"
        return "検証済みの初期ポリシーでお送りします。"

    from .resolver import latest_strategy_snapshot, strategy_path
    from .resolver.improve import read_strategy_for_game

    current_path = strategy_path(state_dir, game_name)
    current = read_strategy_for_game(game_name, current_path)
    previous = latest_strategy_snapshot(state_dir, game_name)
    if previous is None:
        return "比較に使える同じゲームの過去戦略記録が見つからないため、現在の戦略でお送りします。"

    missing = object()
    changes = []
    for key in sorted(set(previous) | set(current)):
        old, new = previous.get(key, missing), current.get(key, missing)
        if old == new:
            continue
        old_text = "なし" if old is missing else _strategy_value_text(old)
        new_text = "なし" if new is missing else _strategy_value_text(new)
        changes.append(f"{key} {old_text}→{new_text}")
    if not changes:
        return "前回と同じ戦略でお送りします。"
    shown = "、".join(changes[:3])
    extra = f"ほか{len(changes) - 3}件" if len(changes) > 3 else ""
    return f"前回から戦略を調整しました（{shown}{extra}）。"


def _strategy_value_text(value) -> str:
    if isinstance(value, bool):
        return "有効" if value else "無効"
    if isinstance(value, (int, float)):
        return str(value)
    if value is None:
        return "未設定"
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return text if len(text) <= 32 else text[:29] + "…"


PRESENTATION_NOT_READY = "RetroArch native presentation is not ready"
PRESENTATION_RETRY_LIMIT = 45  # x 2 s: a presenter still starting under load (Issue #1280)

# #1469: while the agent and the corner have published different Hanjuku logic
# generations the new-policy-dependent stall teardown is not taken.  A mixed
# state is transient (each observer re-reads the deployed generation on its next
# observation), but a process that stopped observing must not wedge the corner:
# after this grace the pre-existing teardown applies and the timeout is logged.
HOTLOAD_MIXED_GRACE_SECONDS = 60.0

# 終了時チャット結果まとめの視聴者向け終了理由 (内部の終了コードは出さない)。
# None は end_reason 未設定＝時間切れ通常終了。未知コードは既定文面へ落とす。
_END_CLAUSE = {
    None: "予定時間になりましたので終了しました",
    "game_over": "ゲームオーバーになりました",
    "screen_stalled": "画面停止で終了しました",
    "input_stalled": "入力停滞で終了しました",
    "battle_stalemate": "戦況が膠着したため打ち切りました",
    "manual_saved_stop": "セーブして終了しました",
    "manual_forced_stop": "セーブ失敗で強制終了しました",
    # 起動前の切替失敗でゲームが始まらなかった終了。予定終了や game over と
    # 区別できる文面を出す (#1044)。
    "switch-terminal-before-corner-active": "開始前の切り替えが失敗したため開始できませんでした",
}
# 半熟英雄は grounded な数値本文 (recap_body) の直後にこの一文を続け、
# 終了理由を末尾に置く (音声 recap と同内容、owner rule 2026-09-28)。
_END_HANJUKU_CLOSING = {
    None: "今回の挑戦はここまでです。",
    "game_over": "タイトル画面への復帰を確認し、今回の挑戦はここまでです。",
    "screen_stalled": "画面停止のため、今回の挑戦はここまでです。",
    "input_stalled": "入力が長時間送れなかったため、今回の挑戦はここまでです。",
    "battle_stalemate": "戦況が長時間動かなかったため、今回の挑戦はここまでです。",
    "manual_saved_stop": "セーブして、今回の挑戦はここまでです。",
    "manual_forced_stop": "セーブ失敗による強制終了で、今回の挑戦はここまでです。",
    # 開始前の切替失敗。開始していないのに「遊んだ」にしない (#1044)。
    "switch-terminal-before-corner-active": "開始前の切り替えが失敗したため、今日は挑戦できませんでした。",
}
_END_HANJUKU_CLOSING_DEFAULT = "今回の挑戦はここまでです。"
_END_CLAUSE_DEFAULT = "終了しました"

# Twitch accepts the larger chat budget.  The shared outbound queue mirrors to
# YouTube using its own smaller split budget, so this layer must not force the
# Twitch copy down to YouTube's size.
_END_RESULT_CHAT_MAX_BYTES = 430


def _end_result_chat_parts(text: str) -> list[str]:
    """Split a complete recap into readable Twitch-sized passages.

    The complete story is composed first.  We then pack as many sentences as
    fit, falling back to a clause boundary only for an overlong sentence.
    Parts are deliberately unlabelled: the YouTube mirror may split them again
    with a different transport budget, so a shared part counter would be wrong
    on one of the destinations.
    """
    if not text:
        return []
    if len(text.encode("utf-8")) <= _END_RESULT_CHAT_MAX_BYTES:
        return [text]

    remaining = text
    parts = []
    while remaining:
        encoded = remaining.encode("utf-8")
        if len(encoded) <= _END_RESULT_CHAT_MAX_BYTES:
            parts.append(remaining)
            break
        part = encoded[:_END_RESULT_CHAT_MAX_BYTES].decode("utf-8", "ignore")
        if not part:
            break

        cut = 0
        for marks in ("。！？!?\n", "、，, \t"):
            candidate = max((part.rfind(mark) for mark in marks), default=-1) + 1
            if (
                candidate > 0
                and len(part[:candidate].encode("utf-8"))
                >= _END_RESULT_CHAT_MAX_BYTES // 2
            ):
                cut = candidate
                break
        if cut:
            part = part[:cut]
        parts.append(part)
        remaining = remaining[len(part):]

    return parts


class RetroCornerManager:
    # 終了時の結果まとめチャット投稿。nethack/soren91 系サブコーナーは独自の
    # 終了告知を finish 直後に呼ぶため、それぞれで無効化する。
    announce_end_result = True

    # Catalog adapters whose durable rotation records ``settle_released_failure``
    # may retire for this manager family (#2352). The retro ``game`` manager
    # settles ``game``/``text_game`` records; ``NethackCornerManager`` widens the set to
    # its own ``nethack`` records. A record naming any other adapter never
    # becomes permission here.
    _released_owner_adapters = frozenset({"game", "text_game"})

    def __init__(
        self,
        g: GlobalConfig,
        *,
        config: RetroCornerConfig | None = None,
        coordinator=None,
        now: Callable[[], dt.datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        active_game_reader: Callable[[], str | None] | None = None,
        ensure_runtime: Callable[[], None] | None = None,
        chat: Callable[[str], None] | None = None,
        rng: random.Random | None = None,
        stream_game: Callable[[str], None] | None = None,
        agent_repair: Callable[[str], bool | None] | None = None,
    ):
        self.g = g
        self.config = config or load_retro_corner_config(g)
        self.tz = ZoneInfo(self.config.timezone)
        self.store = GameSwitchStore(g.state_dir)
        if coordinator is None:
            from .corner_catalog import corner_game_matcher
            from .stream_category import commit_hook

            coordinator = GameSwitchCoordinator(
                self.store,
                lambda spec: make_coordinator_adapter(g, spec),
                post_commit=commit_hook(g),
                corner_owns_game=corner_game_matcher(g),
            )
        self.coordinator = coordinator
        # The production coordinator owns the post-commit category hook.
        # Legacy/test coordinators may not expose it, so retain the local
        # callback only for those paths and never announce a switch twice.
        self._coordinator_announces_stream = callable(
            getattr(coordinator, "post_commit", None)
        )
        self._now = now or (lambda: dt.datetime.now(self.tz))
        self._sleep = sleep
        self._active_game_reader = active_game_reader or self._canonical_active_game
        self._ensure_runtime = ensure_runtime or self._default_ensure_runtime
        self._default_chat = lambda text: enqueue_chat(self.g, text, source="retro-corner")
        self._chat = chat or self._default_chat
        self._rng = rng or random.Random()
        self._stream_game = stream_game or self._default_stream_game
        self._agent_repair = agent_repair or self._default_repair_active_agent
        self.state_path = Path(g.state_dir) / STATE_FILE
        self.lock_path = Path(g.state_dir) / LOCK_FILE
        self.tick_guard_path = Path(g.state_dir) / TICK_GUARD_FILE

    def _default_repair_active_agent(self, game: str) -> bool | None:
        """Repair only the active game's generation-owned agent window."""

        repair = getattr(self.coordinator, "repair_active_agent", None)
        if not callable(repair):
            # Older test doubles and non-agent corners simply have no
            # watchdog capability; the coordinator remains the source of
            # truth for whether a repair is safe.
            return None
        try:
            return repair(game=game)
        except Exception as exc:  # noqa: BLE001 - a watchdog must not end a slot
            print(
                f"[retro-corner] agent repair failed game={game} detail={_safe_detail(exc)}",
                file=sys.stderr,
            )
            return False

    def _repair_active_agent(self, state: dict[str, object]) -> bool | None:
        game = state.get("game")
        if not isinstance(game, str) or not game:
            return None
        try:
            return self._agent_repair(game)
        except Exception as exc:  # noqa: BLE001 - injected probes must be fail-closed
            print(
                f"[retro-corner] agent repair failed game={game} detail={_safe_detail(exc)}",
                file=sys.stderr,
            )
            return False

    def _default_ensure_runtime(self) -> None:
        # Import lazily so ``python -m docich retro-corner`` can route here
        # before the large legacy CLI module is imported. cmd_up is the single
        # existing contract for creating the shared tmux session and validating
        # an external display; with docich.soren-live.toml it does NOT own Xvfb,
        # audio, or FFmpeg.
        from .cli import cmd_up

        rc = cmd_up(self.g)
        if rc != 0:
            raise RetroCornerError(f"docich up が失敗しました (rc={rc})")

    def _local_now(self) -> dt.datetime:
        value = self._now()
        if value.tzinfo is None:
            return value.replace(tzinfo=self.tz)
        return value.astimezone(self.tz)

    def _canonical_active_game(self) -> str | None:
        state, _missing = self.store.canonical.load()
        phase = state.get("phase")
        if phase == "idle":
            return None
        if phase != "ready":
            raise RetroCornerError(f"ゲーム切替が安定phaseではありません: {phase!r}")
        active = state.get("active")
        if not isinstance(active, dict) or not isinstance(active.get("game"), str):
            raise RetroCornerError("canonical active gameを解決できません")
        return active["game"]

    @contextmanager
    def _tick_guard(self) -> Iterator[bool]:
        """同一コーナーの重複 tick を program 待ち行列に積まず弾く単一飛行 guard。"""
        self.tick_guard_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.tick_guard_path.parent, 0o700)
        handle = self.tick_guard_path.open("a+", encoding="utf-8")
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                try:
                    yield True
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def _announce_start_locked(self, state: dict[str, object]) -> None:
        """開始時チャット投稿 (ゲーム説明＋今回戦略の前回比較)。lock 保持中に呼ぶ。

        投稿失敗はコーナー自体を失敗させない。結果は state に記録する。
        """
        if self._scripted_hanjuku(state):
            state['ends_at'] = None
            state['target_matches'] = 1
            state['end_condition'] = 'game_over_or_stalled'
        if state.get("announced"):
            return
        game = state.get("game")
        if not isinstance(game, str) or not game:
            return
        lead = "今回は" if getattr(self.config, "mode", "daily") == "lottery" else "本日は"
        heading = corner_heading(self.g, game)
        text = (
            heading + lead
            + corner_intro(self.g, game)
            + describe_strategy_change(self.g.state_dir, game)
        )
        public_url = corner_public_url(self.g, game)
        if public_url is not None:
            text += f" ゲームURL: {public_url}"
        try:
            self._chat(text)
        except Exception as exc:
            state["announce_error"] = _safe_detail(exc)
            return
        state["announced"] = True
        state.pop("announce_error", None)

    @staticmethod
    def _end_reason_key(state: dict[str, object]) -> str | None:
        """終了理由の辞書キー。未知/非文字列コードは内部語彙を出さず既定文面へ。"""
        reason = state.get("end_reason")
        return reason if isinstance(reason, str) or reason is None else "unknown"

    @staticmethod
    def _played_minutes(
        state: dict[str, object], completed_at: dt.datetime
    ) -> int | None:
        raw = state.get("started_at")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            started = dt.datetime.fromisoformat(raw)
        except ValueError:
            return None
        if started.tzinfo is None:
            started = started.replace(tzinfo=completed_at.tzinfo)
        try:
            seconds = (completed_at - started).total_seconds()
        except TypeError:
            return None
        if seconds < 0.0 or seconds > 7 * 24 * 3600:
            return None
        return max(1, round(seconds / 60))

    def _hanjuku_end_body(self, state: dict[str, object]) -> str | None:
        """半熟英雄の grounded な結果まとめ本文。記録が読めない時は None。"""
        identity = state.get("bot_identity")
        if not isinstance(identity, dict) or not isinstance(
            identity.get("runtime_id"), str
        ):
            return None
        game = state.get("game")
        if not is_hanjuku(game):
            return None
        try:
            from .naming import runtime_directory

            runtime_dir = runtime_directory(self.g.state_dir, identity["runtime_id"])
            run_state = module(game, "hanjuku_hotload").load(runtime_dir, identity)
            if isinstance(run_state, dict):
                run_state = dict(run_state)
                run_state["terminal_reason"] = self._end_reason_key(state)
            return module(game, "hanjuku_commentary").recap_body(runtime_dir, run_state)
        except Exception:
            return None

    def _end_result_text(
        self, state: dict[str, object], completed_at: dt.datetime
    ) -> str:
        """終了時の視聴者向け結果まとめ文面 (チャット投稿用)。

        半熟英雄は decision log と run state から戦評を組み立てる (音声 recap と
        同内容)。他のゲームは ゲーム名＋終了理由＋プレイ時間。
        """
        reason = self._end_reason_key(state)
        if is_hanjuku(state.get("game")):
            body = self._hanjuku_end_body(state)
            if body is not None:
                closing = _END_HANJUKU_CLOSING.get(
                    reason, _END_HANJUKU_CLOSING_DEFAULT
                )
                return f"{body}{closing}"
        game = state.get("game")
        title = game if isinstance(game, str) and game else "ゲーム"
        try:
            title = load_game(self.g, title).title
        except Exception:
            pass
        if is_hanjuku(game) and reason == "game_over":
            clause = "タイトル画面への復帰を確認しました"
        else:
            clause = _END_CLAUSE.get(reason, _END_CLAUSE_DEFAULT)
        minutes = self._played_minutes(state, completed_at)
        duration = (
            f"。約{minutes}分間お楽しみいただきました" if minutes is not None else ""
        )
        return f"{title}は{clause}{duration}。"

    def _announce_end_result_locked(
        self, state: dict[str, object], completed_at: dt.datetime
    ) -> None:
        """終了時の結果まとめチャット投稿。_finish_locked の lock 保持中に呼ぶ。

        投稿/文面作成の失敗はコーナー自体を失敗させない。結果は state に記録する。
        """
        if state.get("end_announced"):
            return
        try:
            for number, part in enumerate(
                _end_result_chat_parts(self._end_result_text(state, completed_at)), 1
            ):
                if is_hanjuku(state.get("game")) and self._chat is self._default_chat:
                    # Keep transport identity out of the visible story. The shared
                    # queue keeps source-based mirror exclusions intact while an
                    # optional run/part dedup key distinguishes equal passages.
                    identity = {
                        "bot_identity": state.get("bot_identity"),
                        "date": state.get("date"),
                        "started_at": state.get("started_at"),
                    }
                    key = hashlib.sha256(
                        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    ).hexdigest()[:24]
                    enqueue_chat(
                        self.g, part, source="retro-corner",
                        delivery_key=f"{key}:part:{number}",
                    )
                else:
                    self._chat(part)
        except Exception as exc:
            state["end_announce_error"] = _safe_detail(exc)
        else:
            state.pop("end_announce_error", None)
        state["end_announced"] = True

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.lock_path.parent, 0o700)
        handle = self.lock_path.open("a+", encoding="utf-8")
        os.chmod(self.lock_path, 0o600)
        try:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RetroCornerError("retro corner処理が既に実行中です") from exc
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    @staticmethod
    def _default_state() -> dict[str, object]:
        return {
            "schema_version": STATE_SCHEMA_VERSION,
            "status": "idle",
            "date": None,
            "game": None,
            "previous_game": None,
            "started_at": None,
            "ends_at": None,
            "completed_at": None,
            "last_error": None,
            "last_error_code": None,
        }

    def _read_state(self) -> dict[str, object]:
        if not self.state_path.is_file():
            return self._default_state()
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RetroCornerError(f"retro corner stateを読み込めません: {_safe_detail(exc)}") from exc
        if not isinstance(state, dict) or state.get("schema_version") != STATE_SCHEMA_VERSION:
            raise RetroCornerError("retro corner state schemaが不正です")
        if state.get("status") not in {
            "idle", "waiting", "starting", "active", "restoring",
            "completed", "interrupted", "failed",
        }:
            raise RetroCornerError("retro corner state statusが不正です")
        return state

    def _write_state(self, state: dict[str, object]) -> None:
        if state.get("status") == "active":
            from .corner_ownership import bind_runtime
            bind_runtime(self.store, state, state.get("game"))
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_path.parent, 0o700)
        atomic_write_json(self.state_path, state)

    def reconcile_failed_rotation_start(self, request_id: str) -> bool:
        """Terminalize a failed switch that never made this corner active.

        A stale ``starting`` record is not evidence of failure: the switch may
        still be draining or rolling back. The durable terminal receipt and a
        stable canonical owner must both prove that this exact switch ended.
        A ``failed`` state is accepted only for a known switch-start error whose
        own terminal rollback receipt carries the same error code. A switch
        quiesce failure (``quiesce_failed``) qualifies: the outgoing runtime is
        kept and restored as ``active``, so the receipt below proves the very
        same property that this method exists for, that the corner never became
        active. The same holds for a target that never became ready
        (``readiness_timeout``): the switch rolled back to the previous game,
        so the corner never became active either. The request-wide deadline
        expiring during the start switch reports ``timeout``
        (``game_switch._failure_code``) and still runs that same rollback, so it
        is accepted for the identical proof (#2187). A preparation failure
        (``prepare_failed``) can also roll back to that proved previous owner.
        """
        from .game_switch import (
            ERROR_AGENT_START_FAILED,
            ERROR_PREPARE_FAILED,
            ERROR_QUIESCE_FAILED,
            ERROR_READINESS_TIMEOUT,
            ERROR_ROLLBACK_FAILED,
            ERROR_START_FAILED,
            GameSwitchBusyError,
        )

        try:
            with self._locked(), self.store.lock(exclusive=False):
                state = self._read_state()
                target = state.get("game")
                previous = state.get("previous_game")
                status = state.get("status")
                failed_start = status == "failed"
                if failed_start:
                    completed_at = state.get("completed_at")
                    try:
                        completed = dt.datetime.fromisoformat(completed_at)
                        completed_ts = completed.timestamp()
                    except (OSError, OverflowError, TypeError, ValueError):
                        return False
                    if (completed.tzinfo is None or completed_ts < 0
                            or state.get("last_error_code") not in {
                                ERROR_START_FAILED, ERROR_AGENT_START_FAILED,
                                ERROR_PREPARE_FAILED,
                                ERROR_QUIESCE_FAILED, ERROR_READINESS_TIMEOUT,
                                ERROR_TIMEOUT, ERROR_ROLLBACK_FAILED,
                            }):
                        return False
                if ((status not in {"starting", "interrupted"} and not failed_start)
                        or (status == "interrupted"
                            and state.get("end_reason") != "switch-terminal-before-corner-active")
                        or state.get("rotation_request_id") != request_id
                        or state.get("switch_request_id") != request_id
                        or not isinstance(target, str)
                        or target not in self.config.games
                        or not isinstance(previous, str)
                        or target == previous):
                    return False
                receipt = self.store.receipts.load(request_id)
                canonical, missing = self.store.canonical.load()
                if receipt is None or missing:
                    return False
                result = receipt.get("result")
                active = canonical.get("active")
                last_result = canonical.get("last_result")
                # last_result is only the newest operation's summary and may
                # now describe a Soren restart. The terminal receipt remains
                # bound to this request; a newer active generation is safe
                # only after all tracked candidate/retiring runtimes cleared.
                # A start whose own rollback also failed (#1937 for the
                # scripted corners) ends with a ``failed`` receipt that has no
                # restored generation: game-switch kept the previous runtime
                # for a reviewed recovery, which later re-leased it. Only the
                # stable canonical below proves that restore finished.
                rollback_failed = (failed_start
                                   and state.get("last_error_code") == ERROR_ROLLBACK_FAILED)
                terminal = "failed" if rollback_failed else "rolled_back"
                if (receipt.get("operation") != "switch"
                        or receipt.get("target") != target
                        or receipt.get("status") != terminal
                        or not isinstance(result, dict)
                        or result.get("request_id") != request_id
                        or result.get("status") != terminal
                        or result.get("operation") != "switch"
                        or (failed_start
                            and result.get("error_code") != state.get("last_error_code"))
                        or result.get("from_game") not in ((None, previous) if rollback_failed
                                                           else (previous,))
                        or result.get("to_game") != target
                        or type(result.get("generation")) is not int
                        or result.get("generation") != receipt.get("generation")
                        or (not rollback_failed
                            and type(result.get("restored_generation")) is not int)
                        or (result.get("cleanup_pending") is not None
                            and result.get("cleanup_pending") is not False)
                        or canonical.get("phase") != "ready"
                        or not isinstance(active, dict)
                        or active.get("game") != previous
                        or type(active.get("generation")) is not int
                        or active.get("generation") < (1 if rollback_failed
                                                       else result.get("restored_generation"))
                        or not active.get("runtime_id")
                        or canonical.get("candidate") is not None
                        or canonical.get("previous") is not None
                        or canonical.get("retiring")
                        or (last_result is not None and not isinstance(last_result, dict))
                        or (isinstance(last_result, dict)
                            and last_result.get("cleanup_pending") is not None
                            and last_result.get("cleanup_pending") is not False)):
                    return False
                if state["status"] in {"starting", "failed"}:
                    updates = dict(
                        status="interrupted",
                        end_reason="switch-terminal-before-corner-active",
                        # The live error fields are cleared (they mean "still
                        # failed"); the cause survives here for the monitor.
                        start_failure_code=_start_failure_code(receipt),
                        last_error=None,
                        last_error_code=None,
                    )
                    if not failed_start:
                        updates["completed_at"] = self._local_now().isoformat()
                    state.update(updates)
                    state.pop("switch_status", None)
                    self._write_state(state)
                return True
        except (RetroCornerError, GameSwitchBusyError):
            # An owner still holds a lock: keep the reservation and retry on
            # the next timer tick, without replaying the switch.
            return False

    def _prelaunch_quiesce_failure_proved(
        self, state: dict[str, object], *, expected_request_id: str | None = None
    ) -> bool:
        """Prove a failed boundary wait never reached the corner (#1044, #1681).

        ``reconcile_failed_rotation_start`` only accepts a ``rolled_back``
        receipt. A switch that fails inside the boundary step can instead leave
        the outgoing runtime active and finish its own receipt as ``failed``.
        The legacy lifecycle-cancel path reports ``quiesce_failed``; the
        request-wide deadline path reports ``timeout`` and may lose the error
        code while the corner wraps a raw deadline exception.

        A receipt is accepted only when it proves all of the following about
        *this* request: it is a ``switch`` to the corner's target, it reached
        terminal ``failed``, and its own result carries one of those two
        reviewed prelaunch codes for the exact ``from_game``/``to_game`` pair.
        If the corner preserved an error code it must match the receipt, with
        one exception: a preserved ``recovery_required`` records that the
        canonical latch interrupted this exact start mid-boundary (the corner
        still never became active), so the terminal receipt's own prelaunch
        code is the binding evidence (#3152). A missing, pruned, non-terminal
        or differently-shaped receipt leaves the ``failed`` state latched.
        When ``expected_request_id`` is given the
        proof is additionally bound to that exact request, so a caller acting
        on one released reservation can never terminalize another request's
        slot (#2352).
        """

        state_error = state.get("last_error_code")
        if (state.get("status") != "failed"
                or state_error not in {
                    None, ERROR_QUIESCE_FAILED, ERROR_TIMEOUT,
                    ERROR_RECOVERY_REQUIRED,
                }):
            return False
        target = state.get("game")
        previous = state.get("previous_game")
        request_id = state.get("switch_request_id")
        if (not isinstance(target, str) or not target
                or not isinstance(previous, str) or not previous
                or target == previous
                or not isinstance(request_id, str) or not request_id
                or (expected_request_id is not None
                    and request_id != expected_request_id)):
            return False
        try:
            receipt = self.store.receipts.load(request_id)
        except StateCorruptError:
            # An unreadable receipt is missing evidence, never permission.
            return False
        if receipt is None:
            return False
        result = receipt.get("result")
        return not (
            receipt.get("request_id") != request_id
            or receipt.get("operation") != "switch"
            or receipt.get("target") != target
            or receipt.get("status") != "failed"
            or not isinstance(result, dict)
            or result.get("request_id") != request_id
            or result.get("operation") != "switch"
            or result.get("status") != "failed"
            or result.get("error_code") not in {
                ERROR_QUIESCE_FAILED, ERROR_TIMEOUT,
            }
            or (state_error is not None
                and state_error != ERROR_RECOVERY_REQUIRED
                and result.get("error_code") != state_error)
            or result.get("from_game") != previous
            or result.get("to_game") != target
        )

    def _canonical_never_switched_to(
        self, canonical: dict[str, object], target: str
    ) -> bool:
        """Accept only a canonical state that still owns another game.

        The terminal receipt above says the switch failed; this says the
        canonical owner was restored and nothing is still in flight.  A
        lingering candidate, a retained previous runtime or a retiring runtime
        all mean some part of that switch is still live, so the corner's
        terminalization would race it.
        """

        if (canonical.get("phase") not in {"idle", "ready"}
                or canonical.get("candidate") is not None
                or canonical.get("previous") is not None
                or canonical.get("retiring")):
            return False
        active = canonical.get("active")
        if active is None:
            return True
        return isinstance(active, dict) and active.get("game") != target

    def _terminalize_prelaunch_quiesce_failure(
        self,
        state: dict[str, object],
        *,
        expected_request_id: str | None = None,
        precommit=None,
    ) -> CornerResult | None:
        """Settle a slot whose switch failed before launch, else ``None``.

        The durable receipt, canonical state, and final corner write are one
        read-side transaction under the shared game-switch store lock.  A
        coordinator writer therefore cannot begin after canonical verification
        and before the corner is terminalized.  Lock contention leaves the
        failed slot untouched and asks the operator to retry later.

        ``precommit`` is an optional zero-argument check that runs after every
        proof and before the corner write.  Returning falsy from it leaves the
        slot ``failed`` and reports ``queued`` so the caller retries the same
        settle on the next tick.  The rotation's released-owner retry uses it
        for the durable stop request: the owner is not retired until that
        request is gone (#2352 review).

        On success the corner is recorded as ``interrupted`` with the same
        terminal vocabulary as ``reconcile_failed_rotation_start`` so the
        rotation ledger can commit the reservation through the ordinary
        ``corner-rotation recover`` step.  The original ``failed`` timestamp is
        preserved: it is the moment the slot really ended, and the rotation
        ledger clamps it exactly like a reconcile-written ``completed_at``.
        """

        if (state.get("status") != "failed"
                or state.get("last_error_code") not in {
                    None, ERROR_QUIESCE_FAILED, ERROR_TIMEOUT,
                    ERROR_RECOVERY_REQUIRED,
                }):
            return None
        target = state.get("game")
        previous = state.get("previous_game")
        request_id = state.get("switch_request_id")
        if (not isinstance(target, str) or not target
                or not isinstance(previous, str) or not previous
                or target == previous
                or not isinstance(request_id, str) or not request_id):
            return None
        try:
            completed_at = dt.datetime.fromisoformat(state["completed_at"])
        except (KeyError, OverflowError, TypeError, ValueError):
            return None
        if completed_at.tzinfo is None or completed_at.timestamp() < 0:
            return None

        try:
            with self.store.lock(exclusive=False):
                # Keep receipt proof, canonical verification, and the corner
                # commit in the same lock interval.  Game-switch writers take
                # this store lock exclusively.
                if not self._prelaunch_quiesce_failure_proved(
                    state, expected_request_id=expected_request_id
                ):
                    return None
                try:
                    canonical, missing = self.store.canonical.load()
                except StateCorruptError:
                    return None
                if missing:
                    return None
                phase = canonical.get("phase")
                if phase in {"failed", "recovery_required"}:
                    return CornerResult(
                        "failed", game=target, previous_game=previous,
                        detail=f"canonical stateが{phase}のため確定しません",
                    )
                if phase not in {"idle", "ready"}:
                    return CornerResult(
                        "queued", game=target, previous_game=previous,
                        detail=f"canonical phase={phase!r} の完了を待っています",
                    )
                if not self._canonical_never_switched_to(canonical, target):
                    return CornerResult(
                        "failed", game=target, previous_game=previous,
                        detail="canonical がtargetを所有中のため確定しません",
                    )
                if precommit is not None and not precommit():
                    # The caller may not retire the owner yet; nothing is
                    # written, so the same settle is retried on the next tick.
                    return CornerResult(
                        "queued", game=target, previous_game=previous,
                        detail="released stop request removal failed",
                    )
                # The proof above already accepted this receipt, and the store
                # lock is still held, so it cannot have changed since.
                try:
                    receipt = self.store.receipts.load(request_id)
                except StateCorruptError:
                    receipt = None
                state.update(
                    status="interrupted",
                    end_reason="switch-terminal-before-corner-active",
                    start_failure_code=_start_failure_code(receipt),
                    last_error=None,
                    last_error_code=None,
                )
                state.pop("switch_status", None)
                # The owner is retired: the pinned release record has done its
                # job and must not outlive the slot it described.
                state.pop("released_settle_pending", None)
                self._write_state(state)
        except GameSwitchBusyError:
            return CornerResult(
                "queued", game=target, previous_game=previous,
                detail="game-switch lockを別writerが保持中のため確定を待っています",
            )
        return CornerResult(
            "succeeded",
            game=target,
            previous_game=previous,
            detail="起動前に失敗した手動起動をinterruptedとして確定",
        )

    def _terminalize_released_finish_failure(
        self,
        state: dict[str, object],
        *,
        expected_request_id: str | None = None,
        precommit=None,
    ) -> CornerResult | None:
        """Settle a released owner that ran to completion, else ``None``.

        ``_terminalize_prelaunch_quiesce_failure`` covers the corner that
        never became active: its failed start switch kept the rotation
        request id in ``switch_request_id``. A corner that finished its run
        and then failed the restore switch is a different durable shape
        (#2479): ``_finish_locked`` recorded the restore request id there
        before the refusal, so the prelaunch proof can never apply and the
        released owner used to stay ``failed`` forever, keeping this shared
        state file out of rotation selection.

        The proofs are re-checked under the shared game-switch store lock in
        the same interval as the corner write, exactly like the prelaunch
        engine. The caller already bound the durable release record to this
        exact request. The owner must be post-start: ``rotation_request_id``
        names the released request, ``completed_at`` records the real end of
        the slot, and ``switch_request_id`` is either a different request id
        (the recorded restore) or already consumed (it is popped only once
        the restore committed). A start failure keeps
        ``switch_request_id == rotation_request_id`` and must stay with the
        prelaunch engine, which deliberately fails closed without its own
        terminal receipt. The canonical plane must be terminal-stable with
        nothing in flight; ``active.game`` is intentionally *not* compared to
        the corner's game, because a leftover corner runtime is the normal
        case the release already proved reclaimable and the next switch
        quiesces it. A parked or mid-flight plane and a non-terminal restore
        receipt defer (``queued``) rather than refusing, so the rotation
        pins the release evidence and retries the same settle.

        On success the corner is recorded ``interrupted`` with the real
        ``completed_at`` and ``finish_reason`` preserved, the error fields
        cleared, and the pinned release record removed.
        """

        if state.get("status") != "failed":
            return None
        owner = state.get("rotation_request_id")
        if (not isinstance(owner, str) or not owner
                or (expected_request_id is not None
                    and owner != expected_request_id)):
            return None
        switch_id = state.get("switch_request_id")
        if switch_id is not None and (
                not isinstance(switch_id, str) or switch_id == owner):
            return None
        target = state.get("game")
        previous = state.get("previous_game")
        if (not isinstance(target, str) or not target
                or (previous is not None
                    and (not isinstance(previous, str) or previous == target))):
            return None
        try:
            completed_at = dt.datetime.fromisoformat(state["completed_at"])
        except (KeyError, OverflowError, TypeError, ValueError):
            return None
        if completed_at.tzinfo is None or completed_at.timestamp() < 0:
            return None

        try:
            with self.store.lock(exclusive=False):
                # A non-terminal restore receipt means the recorded restore
                # is still in flight somewhere; nothing may retire the owner
                # while a request it started can still land.
                if isinstance(switch_id, str):
                    try:
                        restore_receipt = self.store.receipts.load(switch_id)
                    except StateCorruptError:
                        # A corrupt receipt is not the same as an absent one.
                        # Admission refusal may legitimately leave no receipt,
                        # but an unreadable existing receipt cannot prove that
                        # the restore is terminal. Keep the owner pinned and
                        # retry after the receipt is repaired.
                        return CornerResult(
                            "queued", game=target, previous_game=previous,
                            detail="recorded restore request receiptを安全に読み取れないため確定を待っています",
                        )
                    if (isinstance(restore_receipt, dict)
                            and restore_receipt.get("status")
                            not in TERMINAL_RECEIPT_STATUSES):
                        return CornerResult(
                            "queued", game=target, previous_game=previous,
                            detail="recorded restore requestの終端を待っています",
                        )
                try:
                    canonical, missing = self.store.canonical.load()
                except StateCorruptError:
                    return None
                if missing:
                    return None
                phase = canonical.get("phase")
                # A parked or mid-flight plane is a transient the caller
                # retries, not a refusal: the release was already proved and
                # only its pinned record keeps the retry possible.
                if phase not in {"idle", "ready"}:
                    return CornerResult(
                        "queued", game=target, previous_game=previous,
                        detail=f"canonical phase={phase!r} の完了を待っています",
                    )
                if (canonical.get("operation") is not None
                        or canonical.get("request_id") is not None
                        or canonical.get("deadline_at") is not None
                        or canonical.get("candidate") is not None
                        or canonical.get("previous") is not None
                        or canonical.get("retiring")):
                    return CornerResult(
                        "queued", game=target, previous_game=previous,
                        detail="canonical の切替要素の完了を待っています",
                    )
                if precommit is not None and not precommit():
                    return CornerResult(
                        "queued", game=target, previous_game=previous,
                        detail="released stop request removal failed",
                    )
                state.update(
                    status="interrupted",
                    end_reason="released-failure-after-corner-finished",
                    last_error=None,
                    last_error_code=None,
                )
                state.pop("switch_status", None)
                # The owner is retired: the pinned release record has done
                # its job and must not outlive the slot it described.
                state.pop("released_settle_pending", None)
                self._write_state(state)
        except GameSwitchBusyError:
            return CornerResult(
                "queued", game=target, previous_game=previous,
                detail="game-switch lockを別writerが保持中のため確定を待っています",
            )
        return CornerResult(
            "succeeded",
            game=target,
            previous_game=previous,
            detail="終了後に失敗したreleased ownerをinterruptedとして確定",
        )

    def resume_released_restore_request(self) -> CornerResult | None:
        """Re-drive the recorded post-finish restore request to terminal (#6029).

        A corner that finished its run and then failed its restore switch
        keeps that restore request id in ``switch_request_id``. Once the
        rotation has released the owner, ``_terminalize_released_finish_failure``
        correctly refuses to retire while that request can still land -- but
        the request's original driver is gone (``_finish_locked`` already
        returned), the bounded restore replay only accepts *terminal*
        originals (``restore-failure-unproven``), and the plane recovery only
        runs while a reservation is still latched. An orphaned non-terminal
        receipt or in-flight canonical element then defers the settle with no
        owner left to finish it (2026-11-26 NetHack: ``auto_restore`` noop x3
        -> ``restore-recovery-exhausted`` -> ``released-unverified``, the
        owner stayed ``failed`` until an unrelated event terminalized the
        request hours later).

        This is the missing driver, not a looser proof: it resends the exact
        recorded request (same id, operation, target and payload identity),
        which the coordinator's receipt contract converges -- an accepted
        replay is resolved through ``_recover_locked``, a queued head stays
        queued for the FIFO watchdog, and a missing receipt performs the
        restore the corner still owes the base game. Retirement itself still
        requires the terminal receipt and clean canonical proofs inside
        ``settle_released_failure``; this method never writes corner status.

        The attempt budget is durable per recorded request (3 attempts,
        5/15/45 minute backoff) so a permanently failing drive cannot loop
        forever, and the last outcome is recorded in the state file so the
        next recurrence is diagnosable without logs. The coordinator call
        runs outside the corner lock; callers must not hold the store lock.
        """

        with self._locked():
            state = self._read_state()
            if state.get("status") != "failed":
                return None
            switch_id = state.get("switch_request_id")
            owner = state.get("rotation_request_id")
            if (not isinstance(switch_id, str) or not switch_id
                    or switch_id == owner):
                # The prelaunch shape keeps its own reviewed engines; only
                # the post-finish restore request is resumed here.
                return None
            game = state.get("game")
            previous = state.get("previous_game")
            if (not isinstance(game, str) or not game
                    or not isinstance(previous, str) or not previous
                    or previous == game):
                return None
            record = state.get("released_restore_resume")
            if (not isinstance(record, dict)
                    or record.get("request_id") != switch_id):
                record = {"request_id": switch_id,
                          "attempts": 0,
                          "next_attempt_at": 0.0,
                          "last_status": None}
                state["released_restore_resume"] = record
            attempts = record.get("attempts")
            if type(attempts) is not int or attempts < 0:
                attempts = 0
                record["attempts"] = 0
            now = self._local_now().timestamp()
            if attempts >= RELEASED_RESTORE_RESUME_ATTEMPT_LIMIT:
                return None
            next_at = record.get("next_attempt_at")
            if (isinstance(next_at, (int, float))
                    and not isinstance(next_at, bool) and now < next_at):
                return None
            try:
                receipt = self.store.receipts.load(switch_id)
            except (NameValidationError, StateCorruptError,
                    TypeError, ValueError):
                # An unreadable receipt cannot prove the request is dead or
                # alive; the settle engine owns that refusal, so do not add
                # a second driver on top of unproven evidence.
                return None
            if (isinstance(receipt, dict)
                    and receipt.get("status") in TERMINAL_RECEIPT_STATUSES):
                # Already terminal: whatever still defers the settle is
                # canonical-side evidence with its own drivers (plane
                # recovery, FIFO watchdog, retiring cleanup).
                return None
            expected_source = (
                state.get("bot_identity") if is_hanjuku(game) else None
            )
            backoff_index = min(attempts + 1,
                                len(RELEASED_RESTORE_RESUME_BACKOFF_SECONDS)) - 1
            # Persist the budget before the coordinator call so a crash
            # mid-drive cannot re-arm an uncounted attempt: count this
            # attempt and arm its backoff deadline up front. The post-call
            # write below only records the outcome and never re-counts.
            record.update(
                attempts=attempts + 1,
                last_status="in_progress",
                next_attempt_at=(
                    now + RELEASED_RESTORE_RESUME_BACKOFF_SECONDS[backoff_index]
                ),
            )
            self._write_state(state)
        try:
            result = self._invoke_coordinator(
                self.coordinator.switch, previous,
                request_id=switch_id, expected_source=expected_source,
                timeout_s=RESTORE_RECOVERY_TIMEOUT_S,
            )
        except Exception as exc:
            result = CornerResult("failed", game=game, previous_game=previous,
                                  detail=_safe_detail(exc))
        status = getattr(result, "status", None)
        if not isinstance(status, str) or not status:
            status = "unknown"
        error_code = getattr(result, "error_code", None)
        try:
            with self._locked():
                latest = self._read_state()
                resume_record = latest.get("released_restore_resume")
                if (isinstance(resume_record, dict)
                        and resume_record.get("request_id") == switch_id):
                    resume_record.update(
                        last_status=status,
                        last_error_code=(
                            error_code if isinstance(error_code, str) else None
                        ),
                        next_attempt_at=(
                            self._local_now().timestamp()
                            + RELEASED_RESTORE_RESUME_BACKOFF_SECONDS[
                                backoff_index]
                        ),
                    )
                    self._write_state(latest)
        except (RetroCornerError, OSError):
            pass
        if status in {"queued", "in_progress", "busy"}:
            status = "queued"
        elif status not in {"succeeded", "failed"}:
            status = "unknown"
        return CornerResult(
            status,
            game=game,
            previous_game=previous,
            detail=getattr(result, "detail", None),
        )

    def settle_released_failure(self, request_id: str, *, corner_id: str) -> bool | None:
        """Retire this corner's exact released failure (#2352, #2479).

        Two durable shapes are covered: a pre-start failure whose switch
        never made the corner active (#2352), and a released owner that ran
        to completion and then failed its restore switch (#2479).

        The common rotation releases an unproven automatic failure only after
        it proves the shared program slot holds nothing from that request, and
        then asks the adapter to retire its own failed owner. PAPER and Doushi
        implement that hook; the retro ``game`` state had no equivalent, so the
        shared ``retro_corner.json`` stayed ``failed``. ``run_rotation`` then
        refused every later ``game`` corner with "rotation execution owner
        mismatch", and the fixed operator could not clear it either: the
        released ledger stays ``waiting`` while ``recover-failed`` only accepts
        ``recovery_required`` (#2352).

        Three facts must belong to the *same* request before anything is
        written, and all of them are re-checked here under the corner tick lock
        (the shared game-switch store lock is taken inside the terminalization):

        * the durable release record of that exact request for this corner,
          re-read from the ledger — never taken from the caller or from memory,
        * the terminal switch result that proves the corner never became active,
        * the resource state (canonical owner) that proves the slot was
          released.

        A released record for a *newer* request of the same corner names a
        different request and is never permission to retire an older owner.
        ``started_at`` is not an activation proof: a retro start writes it when
        the reservation is made, before the switch runs. Nothing is replayed
        and no new owner is selected.

        ``stop_manual()`` writes a durable stop request while the owner is
        still ``starting``. It is removed as a *precommit* step of the
        terminalization: when the removal fails, the owner stays ``failed`` and
        the next start is still refused, so the same settle is retried on the
        next tick instead of letting the old stop carry over (#2352 review).

        Returns ``True`` when the owner was retired, ``None`` when it is proved
        but not retired yet and the caller must keep this shared state file out
        of selection and retry, and ``False`` when this hook does not apply or
        can never retire the owner.
        """

        if not isinstance(request_id, str) or not request_id:
            return False
        if not isinstance(corner_id, str) or not corner_id:
            return False
        reconcile_rollback = False
        try:
            with self._locked():
                state = self._read_state()
                owner = state.get("rotation_request_id")
                if owner is None:
                    # Older restore-failure rows never gained a rotation id;
                    # the recorded switch request is their only identity.
                    owner = state.get("switch_request_id")
                if state.get("status") != "failed" or owner != request_id:
                    return False
                if not self._released_record_proved(state, corner_id, request_id):
                    return False
                rollback_failed = state.get("last_error_code") == ERROR_ROLLBACK_FAILED
                # A released owner that ran to completion and then failed its
                # restore switch is a different durable shape (#2479): the
                # recorded restore request id replaced the rotation request
                # in ``switch_request_id``, so neither the prelaunch proof
                # nor the start rollback reconciliation can apply. The
                # reviewed post-finish engine retires it instead.
                finish_shape = (
                    isinstance(state.get("switch_request_id"), str)
                    and state.get("switch_request_id") != request_id
                )
                if rollback_failed and not finish_shape:
                    # The prelaunch settle never accepts a failed rollback;
                    # the rolled-back reconciliation below re-proves the
                    # receipt and the stable previous owner under its own
                    # locks, which this tick lock would otherwise block.
                    if not self._clear_released_stop_request():
                        return None
                    reconcile_rollback = True
                    result = None
                elif finish_shape:
                    result = self._terminalize_released_finish_failure(
                        state, expected_request_id=request_id,
                        precommit=self._clear_released_stop_request,
                    )
                else:
                    result = self._terminalize_prelaunch_quiesce_failure(
                        state, expected_request_id=request_id,
                        precommit=self._clear_released_stop_request,
                    )
                    if result is None:
                        result = self._terminalize_released_finish_failure(
                            state, expected_request_id=request_id,
                            precommit=self._clear_released_stop_request,
                        )
                status = getattr(result, "status", None)
                if status == "queued":
                    # Pin the verified release record before answering "retry".
                    # Other corners keep failing while this owner waits, and the
                    # bounded audit can evict this request's last row; the pin
                    # lives in the state being retired, so the retry stays
                    # provable once the blocking cause is fixed (#2354 review).
                    self._record_released_settle_pending(state, corner_id, request_id)
        except (RetroCornerError, GameSwitchBusyError):
            return False
        if reconcile_rollback:
            return True if self.reconcile_failed_rotation_start(request_id) else False
        status = getattr(result, "status", None)
        if status == "succeeded":
            return True
        if status == "queued":
            # The owner is proved but not retired yet (the stop request could
            # not be removed, or the store lock is held). ``None`` tells the
            # rotation to keep this shared state file out of selection and
            # retry, so the release evidence cannot be evicted before it works.
            return None
        return False

    def _record_released_settle_pending(self, state, corner_id, request_id) -> None:
        """Pin the verified release record until this owner is retired."""

        state["released_settle_pending"] = {
            "request_id": request_id,
            "corner_id": corner_id,
            "game": state.get("game"),
            "at": self._local_now().isoformat(),
        }
        self._write_state(state)

    def _clear_released_stop_request(self) -> bool:
        """Clear the retired owner's durable stop request for this state file."""

        from .corner_rotation import (
            clear_rotation_stop_request,
            rotation_stop_requested,
        )

        if not rotation_stop_requested(self.g, self.state_path):
            return True
        return clear_rotation_stop_request(self.g, self.state_path)

    def _released_record_proved(self, state, corner_id, request_id) -> bool:
        """Require the durable rotation record that names THIS request (#2352).

        The rotation's release decision and this corner write are separate
        operations, so the ledger is re-read and matched to the exact request
        that owns the failed state. The per-corner pointer may already name a
        later request; the bounded audit row is what keeps the original
        request's release provable (#2282). Anything unreadable, a different
        corner, a different game, or an adapter outside this manager family's
        ``_released_owner_adapters`` refuses.

        ``released_settle_pending`` is accepted as well: it is written into this
        corner state (never the evictable bounded audit) at the moment the
        ledger proof above held, so a deferred retirement stays provable while
        other corners keep filling the audit (#2354 review).
        """

        game = state.get("game")
        if not isinstance(game, str) or not game:
            return False
        pin = state.get("released_settle_pending")
        if (isinstance(pin, dict)
                and pin.get("request_id") == request_id
                and pin.get("corner_id") == corner_id
                and pin.get("game") == game):
            return True
        from .corner_rotation import LEDGER_FILE

        try:
            ledger = json.loads(
                (Path(self.g.state_dir) / LEDGER_FILE).read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return False
        if not isinstance(ledger, dict):
            return False
        known = ledger.get("known_corners")
        record = known.get(corner_id) if isinstance(known, dict) else None
        if (not isinstance(record, dict)
                or record.get("adapter") not in self._released_owner_adapters):
            return False
        if record.get("adapter") == "text_game":
            # The catalog row names the parent, while the durable execution
            # state names the concrete subgame selected inside that parent.
            # The manager's scoped games are the only proof that the concrete
            # owner belongs to this text-game row.
            if (record.get("game") != corner_id
                    or game not in set(getattr(self.config, "games", ()) or ())):
                return False
        elif record.get("game") != game:
            return False
        released = ledger.get("released_requests")
        pointer = released.get(corner_id) if isinstance(released, dict) else None
        if isinstance(pointer, dict) and pointer.get("request_id") == request_id:
            return True
        audit = ledger.get("failed_corners")
        return isinstance(audit, list) and any(
            isinstance(row, dict)
            and row.get("corner") == corner_id
            and row.get("request_id") == request_id
            and row.get("resolution") == "released-unverified"
            for row in audit
        )

    def _due_game(self, now: dt.datetime, state: dict) -> str | None:
        games = self.config.games if getattr(self.config, "daily_each_game", False) else [select_game(self.config.games, now.date())]
        attempted = state.get("daily_attempts", {}).get(now.date().isoformat(), [])
        for game in sorted(games, key=lambda name: (scheduled_start(self.config, name, now.date()), name)):
            if game not in attempted and now >= scheduled_start(self.config, game, now.date()):
                return game
        return None

    def _validate_games(self, names: list[str] | None = None) -> None:
        for name in names if names is not None else self.config.games:
            try:
                game = load_game(self.g, name)
            except Exception as exc:
                raise RetroCornerError(
                    f"retro corner対象ゲームを読み込めません ({name}): {_safe_detail(exc)}"
                ) from exc
            retro = game.raw.get("retro_corner", {})
            if not isinstance(retro, dict):
                raise RetroCornerError(f"{name} の [retro_corner] はtableである必要があります")
            enabled = retro.get("enabled", True)
            if type(enabled) is not bool:
                raise RetroCornerError(f"{name} の retro_corner.enabled はtrue/falseが必要です")
            if not enabled:
                raise RetroCornerError(f"retro corner対象は登録済みですが無効です: {name}")
            if game.adapter not in {"cli", "retroarch", "browser"}:
                raise RetroCornerError(
                    f"retro corner対象はCLI、RetroArchまたはBrowserゲームに限定されます: {name}"
                )
            if game.adapter == "browser" and game.lifecycle.require_round_boundary is not False:
                raise RetroCornerError(
                    f"Browserのretro corner対象はlifecycle.require_round_boundary=falseが必要です: {name}"
                )
            if game.adapter == "retroarch" and game.lifecycle.require_round_boundary is not True:
                raise RetroCornerError(
                    f"RetroArchのretro corner対象はlifecycle.require_round_boundary=trueが必要です: {name}"
                )
            corner_raw = game.raw.get("corner", {}) if isinstance(game.raw, dict) else {}
            self_play = isinstance(corner_raw, dict) and corner_raw.get("self_play") is True
            if game.agent.enabled is not True and not self_play:
                raise RetroCornerError(f"retro corner対象はagent.enabled=trueが必要です: {name}")

    @staticmethod
    def _require_success(result, action: str) -> None:
        if getattr(result, "status", None) != "succeeded":
            error_code = getattr(result, "error_code", None)
            detail = (
                getattr(result, "detail", None)
                or error_code
                or "unknown"
            )
            raise RetroCornerTransitionError(
                f"{action} に失敗しました: {_safe_detail(detail)}",
                error_code=error_code if isinstance(error_code, str) else None,
            )

    def _canonical_phase(self) -> str | None:
        """Read only the canonical phase used to gate automatic recovery."""

        canonical, _missing = self.store.canonical.load()
        phase = canonical.get("phase")
        return phase if isinstance(phase, str) else None

    def _recover_canonical_failure(self):
        """Recover one canonical ``failed`` state without touching a live drain.

        ``GameSwitchCoordinator.recover`` already contains the detailed
        cleanup contract.  This wrapper only decides whether the corner is
        allowed to call it: an in-progress boundary or an explicitly
        unrecoverable canonical state is never guessed at or force-reset.
        """

        recover = getattr(self.coordinator, "recover", None)
        if not callable(recover):
            return None
        canonical, _missing = self.store.canonical.load()
        if canonical.get("phase") != "failed":
            return None
        previous = canonical.get("previous")
        active = canonical.get("active")
        abandon_program_view = (
            isinstance(previous, dict)
            and previous.get("adapter") == "program"
            and active is None
        )
        try:
            return recover(abandon_program_view=abandon_program_view)
        except TypeError:
            # Keep compatibility with narrow test doubles and older deployed
            # coordinator shims; the real coordinator accepts this keyword.
            return recover()

    @staticmethod
    def _transition_error_code(exc: BaseException) -> str | None:
        value = getattr(exc, "error_code", None)
        return value if isinstance(value, str) else None

    def _transition_recovery_allowed(self, exc: BaseException) -> bool:
        """Return true only for the exact canonical-failure retry contract."""

        return (
            self._transition_error_code(exc) == ERROR_RECOVERY_REQUIRED
            and self._canonical_phase() == "failed"
        )

    def _transition_to_start(
        self,
        current: str | None,
        target: str,
        *,
        request_id: str,
        timeout_s: float,
    ):
        """Bound retro startup without breaking older fixed-corner overrides."""

        method = self._transition_to
        try:
            parameters = tuple(inspect.signature(method).parameters.values())
            accepts_kwargs = any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            accepts_timeout_s = accepts_kwargs or any(
                parameter.name == "timeout_s" for parameter in parameters
            )
            accepts_boundary_cap = accepts_kwargs or any(
                parameter.name == "allow_boundary_timeout_extension"
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_timeout_s = True
            accepts_boundary_cap = True
        kwargs = {"request_id": request_id}
        if accepts_timeout_s:
            kwargs["timeout_s"] = timeout_s
        if accepts_boundary_cap:
            kwargs["allow_boundary_timeout_extension"] = False
        return method(current, target, **kwargs)

    def _transition_once(
        self,
        current: str | None,
        target: str,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        allow_boundary_timeout_extension: bool = True,
    ):
        """Execute one transition attempt, without implicit recovery."""

        if current == target:
            # A queued switch can become redundant after an operator or a
            # recovery process has already brought the target back.  Let the
            # coordinator terminalize that receipt so it cannot block later
            # FIFO requests; a fresh request still remains a local no-op.
            receipt = self.store.receipts.load(request_id) if request_id else None
            if receipt is None:
                return None
            recorded_operation = receipt.get("operation")
            if recorded_operation == "switch":
                result = self._invoke_coordinator(
                    self.coordinator.switch,
                    target,
                    request_id=request_id,
                    timeout_s=timeout_s,
                    allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                )
                action = f"{current}->{target} switch"
            elif recorded_operation == "start":
                result = self._invoke_coordinator(
                    self.coordinator.start,
                    target,
                    request_id=request_id,
                    timeout_s=timeout_s,
                    allow_boundary_timeout_extension=allow_boundary_timeout_extension,
                )
                action = f"{target} start"
            else:
                return None
            if getattr(result, "status", None) in PENDING_SWITCH_STATUSES:
                return result
            self._require_success(result, action)
            self._announce_after_switch(target)
            return result
        if current is None:
            result = self._invoke_coordinator(
                self.coordinator.start,
                target,
                request_id=request_id,
                timeout_s=timeout_s,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
            action = f"{target} start"
        else:
            result = self._invoke_coordinator(
                self.coordinator.switch,
                target,
                request_id=request_id,
                timeout_s=timeout_s,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
            action = f"{current}->{target} switch"
        if getattr(result, "status", None) in PENDING_SWITCH_STATUSES:
            return result
        self._require_success(result, action)
        self._announce_after_switch(target)
        return result

    def _transition_to(
        self,
        current: str | None,
        target: str,
        *,
        request_id: str | None = None,
        timeout_s: float | None = None,
        allow_boundary_timeout_extension: bool = True,
    ):
        """Transition once, then recover/retry only a canonical failed state."""

        try:
            return self._transition_once(
                current,
                target,
                request_id=request_id,
                timeout_s=timeout_s,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )
        except RetroCornerTransitionError as exc:
            if not self._transition_recovery_allowed(exc):
                raise
            recovered = self._recover_canonical_failure()
            if getattr(recovered, "status", None) != "succeeded":
                raise
            return self._transition_once(
                current,
                target,
                request_id=request_id,
                timeout_s=timeout_s,
                allow_boundary_timeout_extension=allow_boundary_timeout_extension,
            )

    @staticmethod
    def _invoke_coordinator(
        method,
        target=None,
        *,
        request_id: str | None = None,
        expected_source=None,
        timeout_s: float | None = None,
        allow_boundary_timeout_extension: bool = True,
    ):
        """Call old test doubles and current coordinators with one bounded request."""

        try:
            parameters = tuple(inspect.signature(method).parameters.values())
            accepts_kwargs = any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            accepts_request_id = accepts_kwargs or any(
                parameter.name == "request_id" for parameter in parameters
            )
            accepts_timeout_s = accepts_kwargs or any(
                parameter.name == "timeout_s" for parameter in parameters
            )
            accepts_boundary_cap = accepts_kwargs or any(
                parameter.name == "allow_boundary_timeout_extension"
                for parameter in parameters
            )
        except (TypeError, ValueError):
            accepts_request_id = True
            accepts_timeout_s = True
            accepts_boundary_cap = True
        kwargs = (
            {"request_id": request_id}
            if request_id is not None and accepts_request_id
            else {}
        )
        if timeout_s is not None and accepts_timeout_s:
            kwargs["timeout_s"] = timeout_s
        if accepts_boundary_cap:
            kwargs["allow_boundary_timeout_extension"] = (
                allow_boundary_timeout_extension
            )
        if expected_source is not None:
            # Never silently drop the fence for an older coordinator/test double.
            kwargs["payload"] = {"expected_source": expected_source}
        return method(**kwargs) if target is None else method(target, **kwargs)

    def _announce_stream_game(self, game: str | None) -> None:
        """Let the stream's category/title follow the game that now runs.

        Strictly best-effort, and only after the coordinator has committed the
        switch: a stale category is cosmetic, whereas failing a switch because
        Twitch was unreachable would take the game itself down.
        """
        if not isinstance(game, str) or not game:
            return
        try:
            self._stream_game(game)
        except Exception as exc:
            print(
                f"[stream-game] status=failed game={game} detail={_safe_detail(exc)}",
                file=sys.stderr,
            )

    def _announce_after_switch(self, game: str | None) -> None:
        """Announce only when the coordinator has no post-commit hook."""
        if not self._coordinator_announces_stream:
            self._announce_stream_game(game)

    def _default_stream_game(self, game: str) -> None:
        from .stream_category import announce_stream_game

        announce_stream_game(self.g, game)

    @staticmethod
    def _state_result(state: dict[str, object]) -> CornerResult:
        game = state.get("game")
        previous = state.get("previous_game")
        detail = state.get("last_error")
        return CornerResult(
            str(state.get("status") or "idle"),
            game=game if isinstance(game, str) else None,
            previous_game=previous if isinstance(previous, str) else None,
            detail=detail if isinstance(detail, str) else None,
        )

    def improve_once(
        self,
        date_str: str,
        *,
        agents: str | None = None,
        matches: int | None = None,
        margin_pct: float | None = None,
        dry_run: bool = False,
        game: str | None = None,
        window: tuple[float, float] | None = None,
        request_id: str | None = None,
    ) -> dict:
        from .corner_improve import run_corner_improve

        if game is None:
            try:
                game = select_game(self.config.games, dt.date.fromisoformat(date_str))
            except ValueError as exc:
                raise RetroCornerError(f"日付が不正です: {date_str}") from exc
        else:
            try:
                game = validate_game_name(game)
            except NameValidationError as exc:
                raise RetroCornerError(f"ゲーム名が不正です: {game}") from exc
        agents = self.config.improve_agents if agents is None else agents
        matches = self.config.improve_matches if matches is None else matches
        margin_pct = float(self.config.improve_margin_pct) if margin_pct is None else margin_pct
        if type(matches) is not int or not 1 <= matches <= 10:
            raise RetroCornerError("improve matches は1-10の整数である必要があります")
        if (
            isinstance(margin_pct, bool)
            or not isinstance(margin_pct, (int, float))
            or not 0 <= float(margin_pct) <= 100
        ):
            raise RetroCornerError("improve margin-pct は0-100の数値である必要があります")
        return run_corner_improve(
            self.g,
            game=game,
            date_str=date_str,
            agents=agents,
            matches=matches,
            margin_pct=float(margin_pct),
            dry_run=dry_run,
            window=window,
            rotation_request_id=request_id,
        )

    def _finish_locked(self, state: dict[str, object], completed_at: dt.datetime) -> CornerResult:
        if state.get("status") in {"active", "restoring"}:
            from .corner_ownership import verify_runtime
            verify_runtime(self.store, state, state.get("game"))
        game = state.get("game")
        previous = state.get("previous_game")
        if not isinstance(game, str):
            raise RetroCornerError("active retro corner stateにgameがありません")
        try:
            current = self._active_game_reader()
        except RetroCornerError:
            # A queued restore may be retried while another boundary drain is
            # still visible in canonical state.  The canonical active runtime
            # is safe to inspect and keeps the corner from being marked as a
            # terminal failure merely because the reader refuses non-ready
            # state.
            canonical, _missing = self.store.canonical.load()
            active = canonical.get("active")
            current = active.get("game") if isinstance(active, dict) else None
        if current != game:
            state.update(
                status="interrupted",
                completed_at=completed_at.isoformat(),
                last_error=None,
                last_error_code=None,
            )
            self._write_state(state)
            return self._state_result(state)

        expected_source = None
        if is_hanjuku(game):
            expected_source = state.get('bot_identity')
            if not isinstance(expected_source, dict):
                raise RetroCornerError('Hanjuku runtime identity missing before restore')
        request_id = state.get("switch_request_id")
        if not isinstance(request_id, str):
            request_id = new_request_id()
            state["switch_request_id"] = request_id
        state["status"] = "restoring"
        self._write_state(state)
        if expected_source is not None:
            # docich#4250 (a): a round_boundary timeout keeps this source active,
            # so the next switch must carry the manual save request the adapter
            # consumes; otherwise it waits for terminal evidence and times out again.
            self._prepare_resume_manual_save(state, request_id, expected_source)
        try:
            if previous is None:
                result = self._invoke_coordinator(
                    self.coordinator.stop, request_id=request_id, expected_source=expected_source
                )
                action = "retro corner stop"
            elif isinstance(previous, str) and previous != game:
                result = self._invoke_coordinator(
                    self.coordinator.switch, previous, request_id=request_id, expected_source=expected_source
                )
                action = f"{game}->{previous} restore"
            else:
                result = None
                action = "retro corner restore"
            if getattr(result, "status", None) in PENDING_SWITCH_STATUSES:
                state["switch_status"] = getattr(result, "status", "queued")
                self._write_state(state)
                return CornerResult(
                    "queued",
                    game=game,
                    previous_game=previous if isinstance(previous, str) else None,
                    detail=getattr(result, "detail", None)
                    or "ゲーム切替キューで順番待ちです",
                )
            if result is not None:
                self._require_success(result, action)
            # The corner restores the old game without going through
            # _transition_to, so announce here as well; otherwise the
            # category stays on the corner's game after it ends.
            if isinstance(previous, str) and previous != game:
                self._announce_after_switch(previous)
            state.update(
                status="completed",
                completed_at=completed_at.isoformat(),
                last_error=None,
                last_error_code=None,
            )
            state["restore_request_id"] = request_id
            if state.pop("manual_stop_requested", False):
                state["end_reason"] = "manual_saved_stop"
                from .naming import runtime_directory
                from .retroarch_boundary import BOUNDARY_FILE, read_record
                boundary = read_record(runtime_directory(self.g.state_dir, expected_source['runtime_id']) / BOUNDARY_FILE)
                if (boundary.get('outcome') == 'manual_forced_stop'
                        and boundary.get('request_id') == request_id
                        and all(boundary.get(key) == expected_source.get(key) for key in
                                ('game', 'runtime_id', 'generation', 'lease_id'))):
                    state['end_reason'] = 'manual_forced_stop'
            state.pop("switch_request_id", None)
            state.pop("switch_status", None)
            # Persist the terminal corner state before handing control to the
            # independent improvement service.  systemd-run may start the
            # child immediately; if it reads the old active state first, the
            # improvement command returns wrong-status and silently skips.
            self._write_state(state)
            # 終了時の結果まとめは terminal 確定後・improve 起動前のここで
            # 投稿する。improve 起動の成否に結果まとめは依存させない。
            if self.announce_end_result:
                self._announce_end_result_locked(state, completed_at)
            self._write_state(state)
            return self._state_result(state)
        except Exception as exc:
            state.update(
                status="failed",
                completed_at=completed_at.isoformat(),
                last_error=_safe_detail(exc),
                last_error_code=self._transition_error_code(exc),
            )
            self._write_state(state)
            if isinstance(exc, RetroCornerError):
                raise
            raise RetroCornerError(_safe_detail(exc)) from exc

    def _parse_ends_at(self, state: dict[str, object]) -> dt.datetime | None:
        raw = state.get("ends_at")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            value = dt.datetime.fromisoformat(raw)
        except ValueError:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=self.tz)
        return value.astimezone(self.tz)

    def _remaining_start_timeout_s(
        self, state: dict[str, object], now: dt.datetime
    ) -> float | None:
        """Bound startup by both the coordinator default and the saved slot."""

        configured = getattr(
            self.coordinator, "default_timeout_s", DEFAULT_REQUEST_TIMEOUT_S
        )
        try:
            default_timeout_s = float(configured)
        except (TypeError, ValueError):
            default_timeout_s = DEFAULT_REQUEST_TIMEOUT_S
        if default_timeout_s <= 0:
            default_timeout_s = DEFAULT_REQUEST_TIMEOUT_S

        # Pre-deadline states written by older releases did not always carry
        # ends_at. Keep those resumable, but never enlarge the coordinator's
        # existing request-wide cap.
        ends_at = self._parse_ends_at(state)
        if ends_at is None:
            return default_timeout_s
        remaining = (ends_at - now).total_seconds()
        if remaining <= 0:
            return None
        return min(remaining, default_timeout_s)

    @staticmethod
    def _start_budget_sufficient(target: str, timeout_s: float | None) -> bool:
        """Admission gate (#3174): refuse to run a doomed switch request.

        The request budget (min of remaining slot time and the coordinator
        cap) must cover the measured drain estimate plus the probe floor
        (SWITCH_MIN_START_BUDGET_S).  Below that the request cannot finish
        drain+readiness before its deadline, so it deterministically hits
        timeout -> rollback and leaves a claimed hanjuku-resume request that
        poisons later rotations.  A request budget of None means the slot is
        already over, which is also insufficient.

        Only Hanjuku-family targets are gated: both constants were measured on
        the hanjuku resume path (materialize->restore) and the residual claim
        that poisons later rotations is specific to the resume claim step.
        Other adapters were not measured and stay ungated for now.
        """

        if not is_hanjuku(target):
            return True
        return timeout_s is not None and timeout_s >= SWITCH_MIN_START_BUDGET_S

    @staticmethod
    def _succeeded_start_receipt_matches_active(
        canonical: dict[str, object],
        receipt: dict[str, object],
        *,
        request_id: str,
        target: str,
    ) -> bool:
        """Prove an exact terminal start before reconnecting the corner."""

        result = receipt.get("result")
        identity = result.get("active_runtime") if isinstance(result, dict) else None
        active = canonical.get("active")
        keys = ("game", "runtime_id", "generation", "lease_id")
        return bool(
            canonical.get("phase") == "ready"
            and canonical.get("request_id") is None
            and isinstance(active, dict)
            and isinstance(identity, dict)
            and all(active.get(key) == identity.get(key) for key in keys)
            and identity.get("game") == target
            and type(identity.get("generation")) is int
            and identity["generation"] >= 1
            and all(
                isinstance(identity.get(key), str) and identity[key]
                for key in ("runtime_id", "lease_id")
            )
            and receipt.get("request_id") == request_id
            and receipt.get("status") == "succeeded"
            and receipt.get("target") == target
            and receipt.get("operation") in {"start", "switch"}
            and receipt.get("runtime_id") == identity.get("runtime_id")
            and receipt.get("generation") == identity.get("generation")
            and result.get("request_id") == request_id
            and result.get("status") == "succeeded"
            and result.get("to_game") == target
        )

    @staticmethod
    def _terminal_start_receipt_matches_inactive(
        canonical: dict[str, object],
        receipt: dict[str, object],
        *,
        request_id: str,
        target: str,
        previous: str | None,
    ) -> bool:
        """Prove an exact failed start left no target runtime in flight."""

        result = receipt.get("result")
        active = canonical.get("active")
        status = receipt.get("status")
        operation = receipt.get("operation")
        if (
            canonical.get("phase") not in {"idle", "ready"}
            or canonical.get("request_id") is not None
            or canonical.get("candidate") is not None
            or canonical.get("previous") is not None
            or canonical.get("retiring")
            or not isinstance(result, dict)
            or status not in {"failed", "rolled_back"}
            or operation not in {"start", "switch"}
            or receipt.get("request_id") != request_id
            or receipt.get("target") != target
            or result.get("request_id") != request_id
            or result.get("operation") != operation
            or result.get("status") != status
            or result.get("from_game") != previous
            or result.get("to_game") != target
            or type(result.get("generation")) is not int
            or result.get("generation") != receipt.get("generation")
            or (result.get("cleanup_pending") is not None
                and result.get("cleanup_pending") is not False)
        ):
            return False
        if previous is None:
            if active is not None or operation != "start":
                return False
        elif (
            not isinstance(active, dict)
            or active.get("game") != previous
            or operation != "switch"
        ):
            return False
        if status == "failed":
            return result.get("error_code") in {
                ERROR_QUIESCE_FAILED,
                ERROR_TIMEOUT,
            }
        restored_generation = result.get("restored_generation")
        return bool(
            type(restored_generation) is int
            and restored_generation >= 1
            and isinstance(active, dict)
            and type(active.get("generation")) is int
            and active["generation"] >= restored_generation
        )

    def _expire_queued_start_locked(
        self,
        state: dict[str, object],
        now: dt.datetime,
        *,
        request_id: str,
        target: str,
        previous: str | None,
        end_reason: str = "start-deadline-expired",
        detail: str = "retro corner start deadline expired before claim",
    ) -> tuple[dict[str, object], CornerResult | None]:
        """Reconcile a committed start, or cancel only an unclaimed queue entry."""

        try:
            with self.store.transaction(blocking=False) as transaction:
                canonical = self.store.canonical.initialize()
                receipt = self.store.receipts.load(request_id)
                if canonical.get("request_id") == request_id:
                    return state, CornerResult(
                        "queued",
                        game=target,
                        previous_game=previous,
                        detail="期限切れ後もgame switchが処理中のため終端を待ちます",
                    )
                if (
                    isinstance(receipt, dict)
                    and self._succeeded_start_receipt_matches_active(
                        canonical,
                        receipt,
                        request_id=request_id,
                        target=target,
                    )
                ):
                    # The coordinator already committed this exact runtime.
                    # Reconnect the corner without replaying the terminal
                    # request or mutating its immutable receipt.
                    self._bind_hanjuku_start(state, receipt)
                    state.pop("switch_request_id", None)
                    state.pop("switch_status", None)
                    state.pop("start_failure_code", None)
                    state.update(
                        status="active",
                        started_at=now.isoformat(),
                        ends_at=(
                            now + dt.timedelta(minutes=self.config.duration_minutes)
                        ).isoformat(),
                        last_error=None,
                        last_error_code=None,
                    )
                    self._write_state(state)
                    return state, None
                if (
                    isinstance(receipt, dict)
                    and self._terminal_start_receipt_matches_inactive(
                        canonical,
                        receipt,
                        request_id=request_id,
                        target=target,
                        previous=previous,
                    )
                ):
                    # An independent FIFO driver or crash recovery already
                    # finished this exact request without ever publishing the
                    # target runtime.  Commit the corner-side terminal state
                    # under the same game-switch lock so a later slot can
                    # proceed; never replay or rewrite the terminal receipt.
                    state.pop("switch_status", None)
                    state.update(
                        status="interrupted",
                        completed_at=now.isoformat(),
                        end_reason="switch-terminal-before-corner-active",
                        start_failure_code=_start_failure_code(receipt),
                        last_error=None,
                        last_error_code=None,
                    )
                    self._write_state(state)
                    return state, CornerResult(
                        "interrupted",
                        game=target,
                        previous_game=previous,
                        detail="terminal game switch never made the corner active",
                    )
                if (
                    not isinstance(receipt, dict)
                    or receipt.get("request_id") != request_id
                    or receipt.get("status") != "queued"
                    or receipt.get("target") != target
                    or receipt.get("operation") not in {"start", "switch"}
                ):
                    return state, CornerResult(
                        "queued",
                        game=target,
                        previous_game=previous,
                        detail="期限切れrequestの安全な取消条件を確認できません",
                    )
                result = {
                    "request_id": request_id,
                    "operation": receipt["operation"],
                    "status": "failed",
                    "from_game": previous,
                    "to_game": target,
                    "generation": receipt.get("generation"),
                    "error_code": ERROR_TIMEOUT,
                    "detail": detail,
                }
                transaction.finish_request(request_id, "failed", result)
        except GameSwitchBusyError:
            return state, CornerResult(
                "queued",
                game=target,
                previous_game=previous,
                detail="期限切れrequestの取消中にgame switch lockが使用中です",
            )

        state.pop("switch_status", None)
        state.update(
            status="interrupted",
            completed_at=now.isoformat(),
            end_reason=end_reason,
            last_error=None,
            last_error_code=None,
        )
        self._write_state(state)
        return state, CornerResult(
            "interrupted",
            game=target,
            previous_game=previous,
            detail=detail,
        )

    def _reconcile_stale_locked(self, now: dt.datetime) -> None:
        state = self._read_state()
        if state.get("status") != "active":
            return
        if self._scripted_hanjuku(state):
            return
        ends_at = self._parse_ends_at(state)
        if ends_at is None or now >= ends_at:
            self._ensure_runtime()
            self._finish_locked(state, now)

    @staticmethod
    def _bind_hanjuku_start(state, transition):
        game = state.get('game')
        if not is_hanjuku(game):
            return
        # Bind the identity committed by THIS start, never whichever runtime
        # happens to be active at the monitor's first observation.
        receipt = (
            transition
            if isinstance(transition, dict)
            else getattr(transition, 'receipt', None)
        )
        result = receipt.get('result') if isinstance(receipt, dict) else None
        identity = result.get('active_runtime') if isinstance(result, dict) else None
        keys = ('game', 'runtime_id', 'generation', 'lease_id')
        if (not isinstance(identity, dict) or set(identity) != set(keys)
                or identity.get('game') != game
                or type(identity.get('generation')) is not int or identity['generation'] < 1
                or not all(isinstance(identity.get(k), str) and identity[k]
                           for k in ('runtime_id', 'lease_id'))
                or receipt.get('status') != 'succeeded'
                or receipt.get('request_id') != state.get('switch_request_id')
                or receipt.get('target') != game
                or identity.get('runtime_id') != receipt.get('runtime_id')
                or identity.get('generation') != receipt.get('generation')
                or result.get('status') != 'succeeded'):
            raise RetroCornerError('Hanjuku start has no committed runtime identity')
        state['bot_identity'] = dict(identity)
        state['bot_runtime_id'] = identity['runtime_id']

    def _begin_locked(
        self,
        now: dt.datetime,
        *,
        scheduled: bool,
        target_override: str | None = None,
        extra_state: dict[str, object] | None = None,
    ) -> tuple[dict[str, object] | None, CornerResult | None]:
        """corner を開始する。target_override (抽選モード) は日次の時刻・試行台帳の判定を
        すべて飛ばし、指定ゲームだけを検証して始める。"""
        self._reconcile_stale_locked(now)
        existing = self._read_state()
        if existing.get("status") == "active":
            if scheduled:
                return None, CornerResult("noop", detail="already-active")
            raise RetroCornerError("retro cornerは既にactiveです")
        if existing.get("status") == "restoring":
            self._ensure_runtime()
            return existing, self._finish_locked(existing, now)
        if (
            existing.get("status") == "starting"
            and isinstance(existing.get("switch_request_id"), str)
        ):
            resumed, resume_result = self._resume_queued_start_locked(existing, now)
            if resume_result is not None:
                return resumed, resume_result
            return resumed, None
        # Immediate start in a rolling/lottery profile must use the same
        # eligibility gate as its timer, including dormant registrations.
        if (
            target_override is None
            and not scheduled
            and getattr(self.config, "mode", "daily") in {"rotation", "lottery"}
        ):
            candidates = self._playable_games()
            if not candidates:
                return None, CornerResult("noop", detail="no-eligible-game")
            target_override = self._rng.choice(candidates)
        # サブクラス corner (soren91/nethack) の config dataclass には新フィールドが
        # 無いため、既定値は getattr で落とす (後方互換)。
        daily_each_game = getattr(self.config, "daily_each_game", False)
        randomize_start = getattr(self.config, "randomize_start", False)
        attempts: dict = {}
        if target_override is not None:
            target = target_override
        else:
            if (
                scheduled
                and not daily_each_game
                and existing.get("date") == now.date().isoformat()
                and existing.get("status") in TERMINAL_STATUSES
            ):
                return None, CornerResult("noop", detail="already-ran-today")

            target = select_game(self.config.games, now.date())
            attempts = dict(existing.get("daily_attempts") or {})
            if daily_each_game:
                due = self._due_game(now, existing)
                if due is None:
                    if set(attempts.get(now.date().isoformat(), [])) >= set(self.config.games):
                        return None, CornerResult("noop", detail="already-ran-today")
                    return None, CornerResult("noop", detail="start-window-not-due")
                target = due
                if scheduled_start(self.config, target, now.date()) > now:
                    return None, CornerResult("noop", detail="start-window-not-due")
                attempts.setdefault(now.date().isoformat(), []).append(target)
            elif randomize_start:
                if scheduled_start(self.config, target, now.date()) > now:
                    return None, CornerResult("noop", detail="start-window-not-due")

        if target_override is not None:
            self._validate_games([target])
        else:
            # Fixed managers (soren91/nethack) now take the same
            # ``(names=None)`` contract, so every path passes the selected
            # target or nothing at all (#996/#998). An unvalidated extra
            # target is rejected rather than silently accepted.
            self._validate_games()
        self._ensure_runtime()
        try:
            previous = self._active_game_reader()
        except RetroCornerError:
            # A concurrent coordinator drain is still allowed to own the
            # canonical transition. Before quiescing, the old runtime remains
            # in ``active``; after quiescing it moves to ``previous`` while
            # ``active`` is empty. Preserve that runtime as the return target
            # and let GameSwitchCoordinator queue this corner's request
            # instead of losing the restore target.
            canonical, _missing = self.store.canonical.load()
            active = canonical.get("active")
            if isinstance(active, dict):
                previous = active.get("game")
            else:
                restore_runtime = canonical.get("previous")
                previous = (
                    restore_runtime.get("game")
                    if isinstance(restore_runtime, dict) else None
                )
        ends_at = now + dt.timedelta(minutes=self.config.duration_minutes)
        if extra_state and extra_state.get("rotation_request_id") and previous == target:
            raise RetroCornerError("rotation target already owned by another execution")
        state = {
            "schema_version": STATE_SCHEMA_VERSION,
            "status": "starting",
            "date": now.date().isoformat(),
            "game": target,
            "previous_game": previous,
            "started_at": now.isoformat(),
            "ends_at": ends_at.isoformat(),
            "completed_at": None,
            "last_error": None,
            "last_error_code": None,
            "switch_request_id": new_request_id(),
        }
        if target_override is not None:
            state["target_matches"] = getattr(self.config, "target_matches", 3)
        elif daily_each_game:
            state["daily_attempts"] = attempts
            state["target_matches"] = getattr(self.config, "target_matches", 3)
        if extra_state:
            state.update(extra_state)
        self._prepare_start_state(state, scheduled=scheduled)
        from .corner_ownership import PrestartCancelled, consume_prestart_cancel, owner_start_lock
        with owner_start_lock(self.state_path) as owner_start_exclusive:
            if not owner_start_exclusive:
                raise RetroCornerError("corner owner start lockを取得できません")
            if consume_prestart_cancel(
                    self.state_path, state.get("rotation_request_id")):
                raise PrestartCancelled()
            self._write_state(state)
        if not self._start_budget_sufficient(
            target, self._remaining_start_timeout_s(state, now)
        ):
            # Early expire before any request is submitted: no receipt, no
            # claim, so nothing residual can poison the next slot.
            state.pop("switch_request_id", None)
            state.update(
                status="interrupted",
                completed_at=now.isoformat(),
                end_reason="start-budget-insufficient",
                last_error=None,
                last_error_code=None,
            )
            self._write_state(state)
            return state, CornerResult(
                "interrupted",
                game=target,
                previous_game=previous,
                detail="switch start budget below drain+probe estimate",
            )
        try:
            transition = self._transition_to_start(
                previous,
                target,
                request_id=state["switch_request_id"],
                timeout_s=self._remaining_start_timeout_s(state, now),
            )
            if getattr(transition, "status", None) in PENDING_SWITCH_STATUSES:
                state["switch_status"] = getattr(transition, "status", "queued")
                self._write_state(state)
                return state, CornerResult(
                    "queued",
                    game=target,
                    previous_game=previous,
                    detail=getattr(transition, "detail", None)
                    or "ゲーム切替キューで順番待ちです",
                )
            self._bind_hanjuku_start(state, transition)
            started = self._local_now()
            state.pop("switch_request_id", None)
            state.pop("switch_status", None)
            state.pop("start_failure_code", None)
            state.update(status="active", started_at=started.isoformat(),
                         ends_at=(started + dt.timedelta(minutes=self.config.duration_minutes)).isoformat())
            self._announce_start_locked(state)
            self._write_state(state)
        except Exception as exc:
            state.update(
                status="failed",
                completed_at=self._local_now().isoformat(),
                last_error=_safe_detail(exc),
                last_error_code=self._transition_error_code(exc),
            )
            self._write_state(state)
            if isinstance(exc, RetroCornerError):
                raise
            raise RetroCornerError(_safe_detail(exc)) from exc
        return state, None

    def _prepare_start_state(self, state: dict[str, object], *, scheduled: bool) -> None:
        """Allow a game corner to persist its own start evidence before dispatch."""


    def _resume_queued_start_locked(
        self, state: dict[str, object], now: dt.datetime
    ) -> tuple[dict[str, object] | None, CornerResult | None]:
        """Retry a corner start whose game-switch request was queued."""

        request_id = state.get("switch_request_id")
        target = state.get("game")
        previous = state.get("previous_game")
        if not isinstance(request_id, str) or not isinstance(target, str):
            return None, None
        if previous is not None and not isinstance(previous, str):
            previous = None
        timeout_s = self._remaining_start_timeout_s(state, now)
        if timeout_s is None or not self._start_budget_sufficient(target, timeout_s):
            # A queued hanjuku request admitted with enough budget can no
            # longer finish drain+probe before its deadline; cancel it only
            # through the unclaimed-receipt path so a claimed request still
            # runs to its terminal state untouched.
            return self._expire_queued_start_locked(
                state,
                now,
                request_id=request_id,
                target=target,
                previous=previous,
                end_reason=(
                    "start-budget-insufficient"
                    if timeout_s is not None
                    else "start-deadline-expired"
                ),
                detail=(
                    "queued switch start budget fell below drain+probe estimate"
                    if timeout_s is not None
                    else "retro corner start deadline expired before claim"
                ),
            )
        try:
            transition = self._transition_to_start(
                previous,
                target,
                request_id=request_id,
                timeout_s=timeout_s,
            )
            if getattr(transition, "status", None) in PENDING_SWITCH_STATUSES:
                state["switch_status"] = getattr(transition, "status", "queued")
                self._write_state(state)
                return state, CornerResult(
                    "queued",
                    game=target,
                    previous_game=previous,
                    detail=getattr(transition, "detail", None)
                    or "ゲーム切替キューで順番待ちです",
                )
            self._bind_hanjuku_start(state, transition)
        except Exception as exc:
            state.update(
                status="failed",
                completed_at=now.isoformat(),
                last_error=_safe_detail(exc),
                last_error_code=self._transition_error_code(exc),
            )
            self._write_state(state)
            if isinstance(exc, RetroCornerError):
                raise
            raise RetroCornerError(_safe_detail(exc)) from exc

        started = self._local_now()
        state.pop("switch_request_id", None)
        state.pop("switch_status", None)
        state.pop("start_failure_code", None)
        state.update(
            status="active",
            started_at=started.isoformat(),
            ends_at=(started + dt.timedelta(minutes=self.config.duration_minutes)).isoformat(),
            last_error=None,
            last_error_code=None,
        )
        self._announce_start_locked(state)
        self._write_state(state)
        return state, None

    def _target_reached(self, state: dict) -> bool:
        """設定試合数の検知: scorelogの当該コーナー開始以降の件数で判定する。"""
        from .resolver.scorelog import parse_timestamp

        target = state.get("target_matches")
        if type(target) is not int or not 1 <= target <= 100:
            return False
        game = state.get("game")
        if not isinstance(game, str) or not game:
            return False
        start_ts = parse_timestamp(state.get("started_at"))
        if start_ts is None:
            return False
        log_path = Path(self.g.state_dir) / "scores" / f"{game}.jsonl"
        try:
            lines = log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False
        count = 0
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("game") != game:
                continue
            ts = parse_timestamp(entry.get("ts"))
            if ts is None:
                continue
            if ts >= start_ts:
                count += 1
        return count >= target

    def _rotation_stop_result(self):
        from .corner_rotation import clear_rotation_stop_request, rotation_stop_requested

        if not rotation_stop_requested(self.g, self.state_path):
            return None
        with self._locked():
            latest = self._read_state()
            # A durable stop request is an operator stop that arrived while the
            # corner was still ``starting``.  Consume it exactly like the
            # direct stop path: a scripted Hanjuku run needs the same request
            # id in ``hanjuku_manual_save.json`` or its restore waits for a
            # round boundary that never comes.  ``failed`` stays untouched
            # here (#4226 owns that slice).
            if latest.get("status") == "active" and self._scripted_hanjuku(latest):
                self._request_hanjuku_save(latest)
            if latest.get("status") in {"active", "restoring"}:
                result = self._finish_locked(latest, self._local_now())
            else:
                result = self._state_result(latest)
        if getattr(result, "status", None) in {"completed", "interrupted"}:
            clear_rotation_stop_request(self.g, self.state_path)
        return result

    def _wait_and_finish(self, state: dict[str, object]) -> CornerResult:
        if self._scripted_hanjuku(state):
            # #3287: the corner monitor is a separate process from the agent,
            # so it binds its own fixed-path snapshot (role=corner). Off means
            # DISABLED: no file and no behaviour change.
            from .agent import telemetry as telemetry_mod
            tel = telemetry_mod.AgentTelemetry.from_env(
                self.g.state_dir, state.get('game') or ORIGINAL, 'corner', role='corner')
            telemetry_mod.set_active(tel)
            try:
                return self._wait_hanjuku(state)
            finally:
                # Flush the corner's own snapshot, then unbind. A state-write
                # failure is logged and never changes the corner result.
                try:
                    tel.flush(force=True)
                except OSError as exc:
                    print(f"[retro-corner] 警告: telemetry の書き出しに失敗しました: {exc}",
                          flush=True)
                finally:
                    telemetry_mod.set_active(telemetry_mod.DISABLED)
        ends_at = self._parse_ends_at(state)
        if ends_at is None:
            raise RetroCornerError("retro corner ends_atが不正です")
        if not state.get("target_matches"):
            stopped = self._rotation_stop_result()
            if stopped is not None:
                return stopped
            remaining = max(0.0, (ends_at - self._local_now()).total_seconds())
            self._sleep(remaining)
            stopped = self._rotation_stop_result()
            if stopped is not None:
                return stopped
            with self._locked():
                latest = self._read_state()
                if latest.get("status") != "active":
                    return self._state_result(latest)
                return self._finish_locked(latest, self._local_now())
        else:
            # 設定試合数で早期終了: 試合境界はwrapperの保存後に訪れる。時間上限
            # ends_at は必ず残し、来なければ従来どおり ends_at で終了する。
            next_agent_repair_at = 0.0
            agent_repair_failed = False
            while True:
                stopped = self._rotation_stop_result()
                if stopped is not None:
                    return stopped
                remaining = max(0.0, (ends_at - self._local_now()).total_seconds())
                self._sleep(min(5.0, remaining))
                with self._locked():
                    latest = self._read_state()
                    if latest.get("status") != "active":
                        return self._state_result(latest)
                    if remaining <= 0.0:
                        return self._finish_locked(latest, self._local_now())
                    now_monotonic = time.monotonic()
                    if now_monotonic >= next_agent_repair_at:
                        repaired = self._repair_active_agent(latest)
                        next_agent_repair_at = now_monotonic + AGENT_REPAIR_POLL_SECONDS
                        if repaired is False and not agent_repair_failed:
                            print(
                                f"[retro-corner] agent repair did not recover game={latest.get('game')}",
                                file=sys.stderr,
                            )
                            agent_repair_failed = True
                        elif repaired is True and agent_repair_failed:
                            print(
                                f"[retro-corner] agent recovered game={latest.get('game')}",
                                file=sys.stderr,
                            )
                            agent_repair_failed = False
                    if self._target_reached(latest):
                        return self._finish_locked(latest, self._local_now())

    def _scripted_hanjuku(self, state):
        game = state.get('game')
        if not is_hanjuku(game):
            return False
        return module(game, 'hanjuku_run').enabled(load_game(self.g, game))

    def _wait_hanjuku(self, state):
        """No fixed session deadline: observe until game-over or 300s stasis."""
        from .adapters import make_adapter
        from .agent import telemetry as telemetry_mod
        from .agent.fence import AgentFence, shared_section
        from .game_switch import DeadlineExceededError, GameSwitchBusyError
        from .naming import runtime_directory
        # The corner state of a running hanjuku corner carries ``game``; an older
        # state only has the owned identity, whose game is authoritative.
        owned = state.get('bot_identity')
        game = state.get('game') or (owned.get('game') if isinstance(owned, dict) else None)
        if not is_hanjuku(game):
            if not isinstance(owned, dict):
                raise RetroCornerError('Hanjuku runtime identity missing before observation')
            game = ORIGINAL
        event = module(game, 'hanjuku_run').event
        hotload = module(game, 'hanjuku_hotload')
        from .adapters.base import AdapterError
        next_repair = 0.
        not_ready = 0
        mixed_since = None
        owned_runtime = state.get('bot_runtime_id')
        owned_identity = state.get('bot_identity')
        if not isinstance(owned_identity, dict):
            raise RetroCornerError('Hanjuku runtime identity missing before observation')
        while True:
            stopped = self._rotation_stop_result()
            if stopped is not None:
                return stopped
            canonical, _missing = self.store.canonical.load()
            active = canonical.get('active') or {}
            if active.get('game') != game:
                with self._locked():
                    return self._finish_locked(self._read_state(), self._local_now())
            if owned_runtime is not None and active.get('runtime_id') != owned_runtime:
                raise RetroCornerError('Hanjuku runtime changed during the corner')
            identity = {k: active.get(k) for k in ('game', 'runtime_id', 'generation', 'lease_id')}
            if owned_identity is not None and identity != owned_identity:
                raise RetroCornerError('Hanjuku runtime identity changed during the corner')
            owned_identity = identity
            owned_runtime = active.get('runtime_id')
            fence = AgentFence(game=active['game'], runtime_id=active['runtime_id'],
                               generation=active['generation'], lease_id=active['lease_id'])
            hanjuku_game = load_game(self.g, game)
            adapter = make_adapter(self.g, hanjuku_game, fence=fence)
            try:
                observation = shared_section(self.g.state_dir, adapter.observe)
            except (DeadlineExceededError, GameSwitchBusyError):
                # Audio/menu maintenance can temporarily own the input gate.
                # A missing observation is not an ending or unchanged frame.
                # Recheck stop requests and canonical ownership on every retry.
                event(runtime_directory(self.g.state_dir, owned_runtime), {
                    'event': 'observation_retry', 'at': time.time(),
                    'reason': 'input_or_switch_busy',
                })
                self._sleep(2.)
                continue
            except AdapterError as exc:
                # g433 (2026-09-28 20:22): one "presentation is not ready"
                # right after the switch killed the manager on the first try
                # and left canonical on a runtime nobody watched (Issue #1280).
                # Only this exact state is retried, and only for a bounded
                # window; any other adapter error still fails closed.
                if str(exc) != PRESENTATION_NOT_READY or not_ready >= PRESENTATION_RETRY_LIMIT:
                    raise
                not_ready += 1
                event(runtime_directory(self.g.state_dir, owned_runtime), {
                    'event': 'observation_retry', 'at': time.time(),
                    'reason': 'presentation_not_ready', 'attempt': not_ready,
                })
                self._sleep(2.)
                continue
            not_ready = 0
            # Persist the corner's fixed capture/spawn counters at the same
            # throttled cadence as the agent (#3287); off is a no-op.
            telemetry_mod.flush_active()
            run = observation.meta.get('hanjuku') or {}
            runtime_dir = runtime_directory(self.g.state_dir, active['runtime_id'])
            # #1469: durably publish the Hanjuku logic generation this corner is
            # executing, and read back the agent's.  The agent publishes through
            # the same trampoline; a mixed pair fails the teardown gate closed.
            hotload.publish(runtime_dir, owned_identity, 'corner')
            terminal_reason = run.get('terminal_reason')
            teardown_allowed, hotload_status = hotload.generation_gate(
                runtime_dir, owned_identity, terminal_reason)
            if teardown_allowed:
                mixed_since = None
            else:
                if mixed_since is None:
                    mixed_since = time.monotonic()
                if time.monotonic() - mixed_since < HOTLOAD_MIXED_GRACE_SECONDS:
                    # Fail closed: the two observers do not agree on the Hanjuku
                    # logic generation that produced this terminal, so the
                    # new-policy-dependent teardown is not taken yet.  Keep
                    # observing (the terminal evidence already holds input) until
                    # the other observer catches up or the grace expires.
                    event(runtime_dir, {'event': 'hotload_generation_hold', 'at': time.time(),
                                        'terminal_reason': terminal_reason, **hotload_status})
                    self._sleep(2.)
                    continue
                # The bounded hold exists so a process that stopped observing
                # cannot block the corner forever (owner 2026-10-14).  Keep the
                # expiry durable and visible: the corner state's ``hotload`` and
                # the read-only diagnostics both carry ``grace_exceeded``, so a
                # teardown taken on disagreeing generations is auditable rather
                # than silent.
                hotload_status = {**hotload_status, 'grace_exceeded': True}
                event(runtime_dir, {'event': 'hotload_generation_timeout', 'at': time.time(),
                                    'terminal_reason': terminal_reason, **hotload_status})
            try:
                narration = module(game, 'hanjuku_narration')
                # Terminal narration is published after observe releases the
                # shared switch lock and before _finish_locked can start the
                # next corner. Ordinary narration keeps its asynchronous path.
                narration.consider(
                    self.g, hanjuku_game, runtime_dir,
                    terminal=bool(run.get('terminal_reason') or run.get('terminal_candidate')))
            except Exception:
                print('[hanjuku-narration] status=consider_failed', file=sys.stderr)
            try:
                hanjuku_periodic = module(game, 'hanjuku_periodic')
                # The corner owns the 15-minute progress recap. The input bot
                # never generates or waits for it; this only publishes a
                # request and starts one detached, bounded worker.
                hanjuku_periodic.tick(
                    self.g, hanjuku_game, runtime_dir, run, owned_identity)
            except Exception:
                print('[hanjuku-periodic] status=tick_failed', file=sys.stderr)
            # Network side channel runs only AFTER shared_section has released
            # the input gate. It re-verifies durable terminal evidence itself.
            # The new-record clip and this prediction round are original-corner
            # only; speedrun has its own RTA wager below, on a separate ledger.
            if is_original(game):
                from .record_clips import consider_hanjuku  # family: original-only
                consider_hanjuku(self.g, owned_identity)
            # Resolved through the hot-load trampoline (#3838): the long-lived
            # corner worker must pick up a deployed predictions change without
            # a process restart. Original corner only (see above).
            prediction = (hotload.module('hanjuku_predictions').tick(
                self.g, owned_identity) if is_original(game) else None)
            if name_of(game) == SPEEDRUN:
                # Speedrun RTA wager. Never lets a prediction failure reach
                # the corner loop.
                try:
                    from .hanjuku_speedrun.rta import predictions as rta_predictions
                    rta_prediction = rta_predictions.tick(self.g)
                except Exception:
                    rta_prediction = {'mode': 'error', 'error': 'unexpected'}
                # Stalemate cutoff poll. The bot only reads the durable
                # decision file; the network poll stays on this side.
                try:
                    from .hanjuku_speedrun.rta import stalemate_poll
                    stalemate_poll_result = stalemate_poll.tick(
                        self.g, runtime_dir, owned_identity, run)
                except Exception:
                    stalemate_poll_result = {'action': 'error'}
            with self._locked():
                latest = self._read_state()
                if latest.get('status') != 'active':
                    return self._state_result(latest)
                latest['prediction'] = prediction
                if name_of(game) == SPEEDRUN:
                    latest['rta_prediction'] = rta_prediction
                    latest['stalemate_poll'] = stalemate_poll_result
                latest['ends_at'] = None
                latest['end_reason'] = run.get('terminal_reason')
                latest['bot_phase'] = run.get('phase')
                latest['bot_actions_sent'] = run.get('actions_sent', 0)
                latest['battles_started'] = run.get('battles_started', 0)
                latest['battles_finished'] = run.get('battles_finished', 0)
                latest['screen_unchanged_seconds'] = run.get('unchanged_seconds', 0)
                latest['bot_runtime_id'] = active['runtime_id']
                latest['bot_identity'] = dict(owned_identity)
                try:
                    from .retroarch_boundary import read_record
                    bot = read_record(runtime_directory(self.g.state_dir, active['runtime_id'])
                                      / 'hanjuku_bot.json', limit=256 * 1024)
                    latest['bot_chart'] = module(game, 'hanjuku_policy').summary(
                        bot.get('policy'))
                    latest['bot_version'] = bot.get('bot_version')
                except Exception:
                    latest['bot_chart'] = None
                try:
                    from .retroarch_boundary import read_record
                    latest['narration'] = module(
                        game, 'hanjuku_narration').delivery_summary(runtime_dir)
                    audio = read_record(runtime_dir / 'audio_volume.json')
                    streams = audio.get('streams') if isinstance(audio.get('streams'), list) else []
                    latest['game_audio'] = {
                        'status': audio.get('status'), 'target_percent': audio.get('target_percent'),
                        'streams': [{k: st.get(k) for k in ('sink', 'volume_percent', 'mute')}
                                    for st in streams[:4] if isinstance(st, dict)]}
                except Exception:
                    latest['game_audio'] = None
                latest['hotload'] = hotload_status
                self._write_state(latest)
                if run.get('terminal_reason') in {'game_over', 'screen_stalled', 'input_stalled', 'game_clear',
                                                  'battle_stalemate'}:
                    # Re-verify durable evidence bound to this runtime,
                    # generation and lease before any teardown; a mismatch
                    # or invalid record raises and fails closed.
                    evidence = hotload.terminal(
                        runtime_directory(self.g.state_dir, active['runtime_id']),
                        hotload.runtime_identity(fence))
                    if evidence is None:
                        raise RetroCornerError('Hanjuku terminal evidence is not durable')
                    latest['terminal_evidence'] = evidence.get('terminal_evidence')
                    latest['terminal_generation'] = evidence.get('generation')
                    if run.get('terminal_reason') == 'game_over':
                        # #1085 L4: collate base/adjusted charts with outcomes
                        # once; a failure must never block the teardown.
                        try:
                            latest['chart_review'] = module(
                                game, 'hanjuku_chart_review').review(
                                    runtime_directory(self.g.state_dir, active['runtime_id']),
                                    hotload.runtime_identity(fence))
                        except Exception as exc:
                            latest['chart_review'] = {'error': type(exc).__name__}
                        # owner 2026-11-26: ゲームオーバーごとに改善用 issue を
                        # 起票する。起票は detached filer に任せ、失敗しても
                        # 終端処理と corner 解放を止めない。
                        try:
                            _month_audit(game).record_game_over(
                                runtime_dir,
                                run=run,
                                identity=owned_identity,
                                rotation_request_id=latest.get('rotation_request_id'),
                                terminal_evidence=evidence,
                                chart_review=latest.get('chart_review'))
                        except Exception as exc:
                            print(
                                f"[hanjuku-game-over-audit] status=failed error={type(exc).__name__}",
                                file=sys.stderr)
                    if run.get('terminal_reason') in {'screen_stalled', 'input_stalled'}:
                        # A screen/input stall ends this corner and releases the
                        # slot to rotation. Record the stop before teardown so
                        # the fix issue carries the measured terminal evidence;
                        # never let filing failure block the teardown.
                        try:
                            _month_audit(game).record_corner_stall(
                                runtime_dir,
                                reason=run.get('terminal_reason'),
                                run=run,
                                identity=owned_identity,
                                rotation_request_id=latest.get('rotation_request_id'),
                                terminal_evidence=evidence)
                        except Exception as exc:
                            print(
                                f"[hanjuku-stall-audit] status=failed error={type(exc).__name__}",
                                file=sys.stderr)
                    if run.get('terminal_reason') == 'battle_stalemate':
                        # Owner 2026-12-23: an attempt cut off for want of
                        # progress is filed as an issue, like a game over. The
                        # same rule: record before teardown, and a filing
                        # failure never blocks it.
                        try:
                            _month_audit(game).record_stalemate(
                                runtime_dir,
                                run=run,
                                identity=owned_identity,
                                rotation_request_id=latest.get('rotation_request_id'),
                                terminal_evidence=evidence)
                        except Exception as exc:
                            print(
                                f"[hanjuku-stalemate-audit] status=failed error={type(exc).__name__}",
                                file=sys.stderr)
                    return self._finish_locked(latest, self._local_now())
                if time.monotonic() >= next_repair:
                    self._repair_active_agent(latest)
                    next_repair = time.monotonic() + AGENT_REPAIR_POLL_SECONDS
            self._sleep(2.)

    def _retry_restoring_tick(self, now: dt.datetime) -> CornerResult | None:
        """Retry a queued corner restore before considering a new slot."""

        with self._locked():
            state = self._read_state()
            if state.get("status") != "restoring":
                return None
            self._ensure_runtime()
            return self._finish_locked(state, now)

    def _verify_restoring_request(self, state: dict[str, object], request_id: str) -> None:
        """Fail closed before replaying a persisted restoration request."""
        if (state.get("status") != "restoring"
                or state.get("rotation_request_id") != request_id
                or not isinstance(state.get("switch_request_id"), str)
                or not state.get("switch_request_id")):
            raise RetroCornerError("restoring request ownership is unverified")
        if not self._scripted_hanjuku(state):
            return

        game = state.get("game")
        identity = state.get("bot_identity")
        identity_keys = {"game", "runtime_id", "generation", "lease_id"}
        if (not isinstance(identity, dict) or set(identity) != identity_keys
                or identity.get("game") != game
                or type(identity.get("generation")) is not int
                or identity["generation"] < 1
                or not isinstance(identity.get("runtime_id"), str)
                or not identity["runtime_id"]
                or not isinstance(identity.get("lease_id"), str)
                or not identity["lease_id"]
                or state.get("bot_runtime_id") != identity["runtime_id"]):
            raise RetroCornerError("Hanjuku runtime identity is unverified before restore")

        reason = state.get("end_reason")
        if reason not in {"game_over", "screen_stalled", "input_stalled", "game_clear", "battle_stalemate"}:
            # Explicit stop paths can enter restoring without a terminal frame.
            # Their source runtime is still fenced by verify_runtime and the
            # coordinator's expected_source check in _finish_locked.
            return
        terminal_generation = state.get("terminal_generation")
        if (type(terminal_generation) is not int
                or terminal_generation != identity["generation"]):
            raise RetroCornerError("Hanjuku terminal generation does not match runtime")

        from .naming import runtime_directory

        evidence = module(game, "hanjuku_hotload").terminal(
            runtime_directory(self.g.state_dir, identity["runtime_id"]), identity
        )
        if (evidence is None
                or evidence.get("terminal_reason") != reason
                or evidence.get("generation") != identity["generation"]
                or evidence.get("terminal_evidence") != state.get("terminal_evidence")):
            raise RetroCornerError("Hanjuku terminal evidence changed before restore")

    def _retry_starting_tick(self, now: dt.datetime) -> CornerResult | None:
        """Retry a queued corner start independently of its schedule window."""

        with self._locked():
            state = self._read_state()
            if (
                state.get("status") != "starting"
                or not isinstance(state.get("switch_request_id"), str)
            ):
                return None
            resumed, result = self._begin_locked(now, scheduled=True)
        if result is not None:
            return result
        if resumed is None:
            return None
        return self._wait_and_finish(resumed)

    @staticmethod
    def _failed_state_is_recoverable(state: dict[str, object]) -> bool:
        """Recognize only failures caused by the canonical recovery gate.

        Older deployed states predate ``last_error_code``.  The legacy detail
        is accepted only as the exact fixed coordinator message, never as a
        general-purpose error string or an operator-supplied command.
        """

        if state.get("status") != "failed":
            return False
        code = state.get("last_error_code")
        if code is not None:
            return code == ERROR_RECOVERY_REQUIRED
        detail = state.get("last_error")
        return isinstance(detail, str) and "canonical stateの復旧が必要です" in detail

    def _retry_failed_tick(self, now: dt.datetime) -> CornerResult | None:
        """Retry a recoverable failed slot before evaluating a new schedule."""

        try:
            state = self._read_state()
        except RetroCornerError:
            raise
        # Restore recovery is an operator action, including legacy failures
        # whose detail also contains the old canonical-recovery phrase.
        if self._restore_failure_candidate(state):
            return None
        if not self._failed_state_is_recoverable(state):
            return None
        return self.recover_failed()

    @staticmethod
    def _cleanup_proved(value: object) -> bool:
        return value is None or value is False

    def _restore_failure_candidate(self, state: dict[str, object]) -> bool:
        """Unknown restore evidence must not fall through to general retry."""

        if state.get("status") != "failed":
            return False
        if state.get("restore_recovery") is not None:
            return True
        request_id = state.get("switch_request_id")
        if (state.get("completed_at") is None or request_id is None
                or request_id == state.get("rotation_request_id")
                or state.get("game") == state.get("previous_game")):
            return False
        try:
            receipt = self.store.receipts.load(request_id)
        except (NameValidationError, StateCorruptError, TypeError, ValueError):
            return True
        # Only a fully correlated terminal start proof can use the separate
        # general-recovery contract. A contradictory target label is not proof.
        result = receipt.get("result") if isinstance(receipt, dict) else None
        previous = state.get("previous_game")
        return not (
            isinstance(receipt, dict) and isinstance(result, dict)
            and receipt.get("request_id") == request_id
            and receipt.get("operation") == ("start" if previous is None else "switch")
            and receipt.get("target") == state.get("game")
            and receipt.get("status") in {"failed", "rolled_back"}
            and result.get("request_id") == request_id
            and result.get("operation") == receipt["operation"]
            and result.get("status") == receipt["status"]
            and result.get("from_game") == previous
            and result.get("to_game") == state.get("game")
            and type(result.get("generation")) is int
            and result.get("generation") == receipt.get("generation")
            and self._cleanup_proved(result.get("cleanup_pending"))
            and (state.get("last_error_code") is None
                 or result.get("error_code") == state["last_error_code"])
        )

    @staticmethod
    def _restore_source_identity(value: object) -> dict[str, object] | None:
        """Own the four source-fence fields, never the old bot lease."""

        if not isinstance(value, dict):
            return None
        keys = ("game", "runtime_id", "generation", "lease_id")
        identity = {key: value.get(key) for key in keys}
        try:
            validate_game_name(identity["game"])
            validate_runtime_id(identity["runtime_id"])
            validate_request_id(identity["lease_id"])
        except (NameValidationError, TypeError, ValueError):
            return None
        generation = identity["generation"]
        if (type(generation) is not int or generation < 1
                or runtime_id_generation(identity["runtime_id"]) != generation):
            return None
        return identity

    @classmethod
    def _restore_canonical_clean(
        cls, canonical: dict[str, object], *, late_cleanup_proved: bool = False
    ) -> bool:
        """A commit receipt alone precedes finalize; check live cleanup too."""

        last_result = canonical.get("last_result")
        return bool(
            canonical.get("phase") == "ready"
            and canonical.get("request_id") is None
            and canonical.get("operation") is None
            and canonical.get("candidate") is None
            and canonical.get("previous") is None
            and canonical.get("retiring") == []
            and (last_result is None or isinstance(last_result, dict))
            and (last_result is None
                 or cls._cleanup_proved(last_result.get("cleanup_pending"))
                 or late_cleanup_proved)
        )

    def _restore_failed_receipt(
        self, state: dict[str, object], *, late_cleanup_proved: bool = False,
        allow_unrecorded_source: bool = False,
    ) -> tuple[dict[str, object], dict[str, object], str, str] | None:
        """Read one original post-completion restore failure, fail closed."""

        if state.get("status") != "failed":
            return None
        game = state.get("game")
        previous = state.get("previous_game")
        request_id = state.get("switch_request_id")
        try:
            validate_game_name(game)
            validate_game_name(previous)
            validate_request_id(request_id)
            completed = dt.datetime.fromisoformat(state["completed_at"])
            completed_ts = completed.timestamp()
        except (KeyError, NameValidationError, OSError, OverflowError,
                TypeError, ValueError):
            return None
        if (game == previous or state.get("rotation_request_id") == request_id
                or completed.tzinfo is None or completed_ts < 0):
            return None
        try:
            receipt = self.store.receipts.load(request_id)
        except StateCorruptError:
            return None
        result = receipt.get("result") if isinstance(receipt, dict) else None
        if (
            not isinstance(receipt, dict)
            or receipt.get("request_id") != request_id
            or receipt.get("operation") != "switch"
            or receipt.get("target") != previous
            or receipt.get("status") not in {"rolled_back", "failed", "succeeded"}
            or type(receipt.get("generation")) is not int
            or receipt["generation"] < 1
            or not isinstance(result, dict)
            or result.get("request_id") != request_id
            or result.get("operation") != "switch"
            or result.get("status") != receipt.get("status")
            or not (result.get("from_game") == game
                    or (allow_unrecorded_source and result.get("from_game") is None))
            or result.get("to_game") != previous
            or type(result.get("generation")) is not int
            or result.get("generation") != receipt["generation"]
            or (not late_cleanup_proved
                and not self._cleanup_proved(result.get("cleanup_pending")))
        ):
            return None
        state_error = state.get("last_error_code")
        if (state_error is not None and receipt["status"] != "succeeded"
                and result.get("error_code") != state_error):
            return None
        return receipt, result, game, previous

    @classmethod
    def _restore_landed_proved(
        cls, canonical: dict[str, object], receipt: dict[str, object]
    ) -> bool:
        """Prove a landed restore only after all retiring resources released."""

        if not cls._restore_canonical_clean(canonical):
            return False
        status = receipt.get("status")
        result = receipt.get("result")
        if status == "succeeded":
            return cls._succeeded_start_receipt_matches_active(
                canonical, receipt, request_id=receipt["request_id"],
                target=receipt["target"],
            )
        if status != "rolled_back" or not isinstance(result, dict):
            return False
        active = cls._restore_source_identity(canonical.get("active"))
        restored_generation = result.get("restored_generation")
        return bool(
            active is not None
            and active["game"] == receipt.get("target")
            and type(restored_generation) is int and restored_generation > 0
            and active["generation"] >= restored_generation
            and cls._cleanup_proved(result.get("cleanup_pending"))
        )

    @classmethod
    def _restore_replay_source_proved(
        cls, canonical: dict[str, object], receipt: dict[str, object],
        expected_source: dict[str, object] | None = None,
        *, late_cleanup_proved: bool = False,
    ) -> dict[str, object] | None:
        """Bind Case B to the failed request's actual retained/rollback owner.

        A matching game name is insufficient after another run starts. The
        latest canonical result must still belong to this terminal request.
        Rolled-back requests bind the restored generation; boundary failures
        additionally carry the complete retained-active identity.
        """

        result = receipt.get("result")
        active = cls._restore_source_identity(canonical.get("active"))
        if (not cls._restore_canonical_clean(canonical, late_cleanup_proved=late_cleanup_proved)
                or not isinstance(result, dict) or active is None
                or active["game"] != result.get("from_game")):
            return None
        if (canonical.get("last_result") != result
                and not (receipt.get("status") == "failed" and expected_source == active)):
            return None
        if receipt.get("status") == "rolled_back":
            restored_generation = result.get("restored_generation")
            if (type(restored_generation) is not int or restored_generation < 1
                    or active["generation"] != restored_generation):
                return None
        elif receipt.get("status") == "failed":
            retained = cls._restore_source_identity(result.get("retained_active"))
            retained_proved = (result.get("failure_phase") == "round_boundary"
                               and result.get("boundary_cancelled") is True
                               and retained == active)
            # A capped FIFO attempt can expire without entering a boundary.
            # Its admitted payload binds the still-identical source; an
            # unrelated or re-leased runtime cannot qualify for another try.
            if not retained_proved and expected_source != active:
                return None
        else:
            return None
        return active

    def _restore_recovery_record(
        self, state: dict[str, object], *, game: str, previous: str
    ) -> dict[str, object] | None:
        """Validate the durable replay ID and its immutable source payload."""

        value = state.get("restore_recovery")
        if not isinstance(value, dict) or set(value) != {
            "request_id", "restore_request_id", "expected_source", "phase",
            "prepared_at", "hard_deadline_at",
        }:
            return None
        try:
            validate_request_id(value.get("request_id"))
            prepared_at = dt.datetime.fromisoformat(value["prepared_at"])
            hard_deadline_at = dt.datetime.fromisoformat(value["hard_deadline_at"])
        except (NameValidationError, TypeError, ValueError):
            return None
        if (prepared_at.tzinfo is None or hard_deadline_at.tzinfo is None
                or hard_deadline_at - prepared_at != dt.timedelta(seconds=RESTORE_RECOVERY_TIMEOUT_S)):
            return None
        source = self._restore_source_identity(value.get("expected_source"))
        if (source is None or source["game"] != game
                or set(value["expected_source"]) != set(source)
                or value.get("restore_request_id") != state.get("switch_request_id")
                or value["request_id"] in (
                    state.get("switch_request_id"), state.get("rotation_request_id")
                )
                or value.get("phase") not in (
                    "prepared", "receipt_pending", "succeeded", "failed", "rolled_back",
                    *PENDING_SWITCH_STATUSES,
                )):
            return None
        return {**value, "expected_source": source}

    def _restore_recovery_receipt(
        self, record: dict[str, object], *, game: str, previous: str
    ) -> dict[str, object] | None:
        """Load only the exact replay operation/payload saved before dispatch."""

        receipt = self.store.receipts.load(record["request_id"])
        if receipt is None:
            return None
        if (receipt.get("request_id") != record["request_id"]
                or receipt.get("operation") != "switch"
                or receipt.get("target") != previous
                or receipt.get("allow_boundary_timeout_extension") is not False
                or receipt.get("hard_deadline_at") != record["hard_deadline_at"]
                or receipt.get("payload_hash") != _request_payload_hash(
                    "switch", previous, {
                        "expected_source": record["expected_source"],
                        "_allow_boundary_timeout_extension": False,
                    }
                )):
            raise StateCorruptError("restore recovery receipt binding differs")
        result = receipt.get("result")
        if receipt.get("status") in {"succeeded", "failed", "rolled_back"}:
            if (not isinstance(result, dict)
                    or result.get("request_id") != record["request_id"]
                    or result.get("operation") != "switch"
                    or result.get("status") != receipt["status"]
                    or result.get("to_game") != previous
                    or type(result.get("generation")) is not int
                    or result.get("generation") != receipt.get("generation")
                    or not self._cleanup_proved(result.get("cleanup_pending"))):
                raise StateCorruptError("restore recovery terminal proof differs")
            if receipt["status"] == "succeeded" and result.get("from_game") != game:
                raise StateCorruptError("restore recovery source differs")
        return receipt

    def _terminalize_restore_failed_locked(
        self, state: dict[str, object], *, game: str, previous: str
    ) -> CornerResult:
        """Caller holds corner + shared store locks and proved full cleanup."""

        state.update(status="interrupted")
        state.pop("switch_status", None)
        self._write_state(state)
        return CornerResult(
            "succeeded", game=game, previous_game=previous,
            detail="restore終端とcleanupを確認してinterruptedとして確定しました",
        )

    def _settle_adopted_restore(self, state: dict[str, object]) -> CornerResult | None:
        """Settle a restore whose switch failed but whose target was adopted live.

        ``recover --adopt-failed-candidate`` publishes the still-running
        failed candidate as canonical active without rewriting the failed
        restore receipt, so the receipt alone can never prove the landing.
        Accept it only when the canonical recover record names this very
        restore (target game and generation), carries the active runtime
        identity, and canonical is fully clean. Anything else returns None and
        leaves the existing fail-closed paths untouched.
        """

        try:
            with self.store.lock(exclusive=False):
                # A rollback_failed receipt may not have recorded its source game.
                evidence = self._restore_failed_receipt(
                    state, late_cleanup_proved=True, allow_unrecorded_source=True,
                )
                if evidence is None:
                    return None
                original, result, game, previous = evidence
                if (original.get("status") != "failed"
                        or result.get("error_code") != "rollback_failed"):
                    return None
                canonical, missing = self.store.canonical.load()
                if missing or not self._restore_canonical_clean(canonical, late_cleanup_proved=True):
                    return None
                last = canonical.get("last_result")
                active = self._restore_source_identity(canonical.get("active"))
                recorded = last.get("active_runtime") if isinstance(last, dict) else None
                if not (
                    isinstance(last, dict) and active is not None
                    and last.get("operation") == "recover"
                    and last.get("status") == "succeeded"
                    and last.get("request_id") == ""
                    and last.get("to_game") == previous
                    and last.get("generation") == original["generation"]
                    and active["game"] == previous
                    and active["generation"] == original["generation"]
                    and isinstance(recorded, dict)
                    and all(recorded.get(key) == active[key] for key in active)
                ):
                    return None
                return self._terminalize_restore_failed_locked(state, game=game, previous=previous)
        except (GameSwitchBusyError, StateCorruptError):
            return None

    def _recover_restore_failed(
        self, state: dict[str, object], *, late_cleanup_proved: bool = False,
        one_shot_replay: bool = False,
    ) -> CornerResult | None:
        """Operator-only proof, durable preparation, and fenced replay."""

        try:
            with self.store.lock(exclusive=False):
                # Only a dedicated owner-fenced caller may supply a verified
                # later cleanup proof. Existing retro and manual paths continue
                # requiring the original terminal receipt to be clean.
                evidence = self._restore_failed_receipt(
                    state, late_cleanup_proved=late_cleanup_proved,
                )
                if evidence is None:
                    if self._restore_failure_candidate(state):
                        return CornerResult("noop", game=state.get("game"),
                                            previous_game=state.get("previous_game"),
                                            detail="restore-failure-unproven")
                    return None
                original, _result, game, previous = evidence
                canonical, missing = self.store.canonical.load()
                if missing:
                    return CornerResult("queued", game=game, previous_game=previous,
                                        detail="canonical stateの照合待ちです")
                has_record = state.get("restore_recovery") is not None
                record = self._restore_recovery_record(state, game=game, previous=previous)
                if has_record and record is None:
                    return CornerResult("noop", game=game, previous_game=previous,
                                        detail="restore-recovery-record-unproven")
                replay = (self._restore_recovery_receipt(record, game=game, previous=previous)
                          if record is not None else None)
                # The automatic NetHack recovery is an exact one-replay owner
                # operation. Its outer admission may read queued R1, then
                # another coordinator writer may terminalize R1 while we wait
                # for this store lock. Detect terminal failure here too, in
                # the same lock interval as the base's replacement decision:
                # never allocate an unrelated R2 after a renewed source lease.
                if (one_shot_replay and isinstance(replay, dict)
                        and replay.get("status") in {"failed", "rolled_back"}):
                    return CornerResult(
                        "failed", game=game, previous_game=previous,
                        detail="bounded restore replay already terminal failed",
                    )
                pending = record is not None and (
                    replay is None or replay.get("status") in {
                        "allocating", "accepted", "queued"
                    }
                )
                # A dead driver resumes through the coordinator with the same
                # durable request, never by selecting another source or ID.
                owns_driver = pending and canonical.get("request_id") == record["request_id"]
                last = canonical.get("last_result")
                owns_commit = bool(
                    pending and isinstance(last, dict) and isinstance(replay, dict)
                    and canonical.get("phase") == "ready"
                    and last.get("request_id") == record["request_id"]
                    and last.get("operation") == "switch"
                    and last.get("status") in {"succeeded", "failed", "rolled_back"}
                    and last.get("from_game") == game and last.get("to_game") == previous
                    and type(last.get("generation")) is int
                    and last["generation"] == replay.get("generation")
                )
                if not owns_driver and not owns_commit and not self._restore_canonical_clean(
                    canonical, late_cleanup_proved=late_cleanup_proved,
                ):
                    return CornerResult("queued", game=game, previous_game=previous,
                                        detail="canonicalと切替cleanupの完了を待っています")
                if pending:
                    if replay is None and record["expected_source"] != self._restore_replay_source_proved(
                        canonical, original, late_cleanup_proved=late_cleanup_proved,
                    ):
                        return CornerResult("noop", game=game, previous_game=previous,
                                            detail="restore-prepared-source-unproven")
                    prepared = record
                elif replay is not None and replay.get("status") == "succeeded":
                    if self._restore_landed_proved(canonical, replay):
                        return self._terminalize_restore_failed_locked(
                            state, game=game, previous=previous
                        )
                    return CornerResult("noop", game=game, previous_game=previous,
                                        detail="restore-recovery-landing-unproven")
                else:
                    active = canonical.get("active")
                    active_game = active.get("game") if isinstance(active, dict) else None
                    if active_game == previous:
                        if self._restore_landed_proved(canonical, original):
                            return self._terminalize_restore_failed_locked(
                                state, game=game, previous=previous
                            )
                        return CornerResult("noop", game=game, previous_game=previous,
                                            detail="restore-failure-unproven")
                    proof = replay if replay is not None else original
                    source = self._restore_replay_source_proved(
                        canonical, proof,
                        expected_source=(record["expected_source"] if record is not None else None),
                        late_cleanup_proved=late_cleanup_proved,
                    )
                    if active_game != game or source is None:
                        return CornerResult("noop", game=game, previous_game=previous,
                                            detail="restore-replay-source-unproven")
                    prepared_at = dt.datetime.now(dt.timezone.utc)
                    prepared = {
                        "request_id": new_request_id(),
                        "restore_request_id": state["switch_request_id"],
                        "expected_source": source,
                        "phase": "prepared",
                        "prepared_at": prepared_at.isoformat(),
                        "hard_deadline_at": (prepared_at + dt.timedelta(seconds=RESTORE_RECOVERY_TIMEOUT_S)).isoformat(),
                    }
                    state["restore_recovery"] = prepared
                    # Persist BEFORE dispatch while both ownership locks hold.
                    # Original completion/error/request evidence is untouched.
                    self._write_state(state)
        except (GameSwitchBusyError, StateCorruptError):
            return CornerResult("queued", game=state.get("game"),
                                previous_game=state.get("previous_game"),
                                detail="restoreのlockまたは証跡照合待ちです")
        return self._replay_restore_failed(state, record=prepared, game=game, previous=previous)

    def _replay_restore_failed(
        self, state: dict[str, object], *, record: dict[str, object],
        game: str, previous: str
    ) -> CornerResult:
        """Resume one recorded payload/ID, preserving the coordinator's cap."""

        try:
            # Admit the exact payload once so its hard deadline survives even
            # a crash before the first coordinator call. Queue retries never
            # allocate another ID or refresh this receipt's deadline.
            with self.store.transaction(blocking=False) as tx:
                if self.store.receipts.load(record["request_id"]) is None:
                    tx.enqueue_request(
                        record["request_id"], "switch", previous,
                        {"expected_source": record["expected_source"]},
                        allow_boundary_timeout_extension=False,
                        hard_deadline_at=record["hard_deadline_at"],
                    )
        except (GameSwitchBusyError, StateCorruptError):
            return CornerResult("queued", game=game, previous_game=previous,
                                detail="同じrestore requestの受付待ちです")
        try:
            result = self._invoke_coordinator(
                self.coordinator.switch, previous, request_id=record["request_id"],
                expected_source=record["expected_source"],
                timeout_s=RESTORE_RECOVERY_TIMEOUT_S,
                allow_boundary_timeout_extension=False,
            )
        except Exception as exc:
            return CornerResult("failed", game=game, previous_game=previous,
                                detail=_safe_detail(exc))
        status = getattr(result, "status", None)
        phase = status if status in {*PENDING_SWITCH_STATUSES, "succeeded", "failed", "rolled_back"} else "receipt_pending"
        state["restore_recovery"] = {**record, "phase": phase}
        self._write_state(state)
        if status in PENDING_SWITCH_STATUSES:
            return CornerResult("queued", game=game, previous_game=previous,
                                detail="同じrestore requestの完了を待っています")
        if status != "succeeded":
            return CornerResult(
                "failed", game=game, previous_game=previous,
                detail=_safe_detail(getattr(result, "detail", None)
                                    or getattr(result, "error_code", None)
                                    or "restore再実行に失敗しました"),
            )
        try:
            with self.store.lock(exclusive=False):
                canonical, missing = self.store.canonical.load()
                receipt = self._restore_recovery_receipt(record, game=game, previous=previous)
                if (missing or not self._cleanup_proved(getattr(result, "cleanup_pending", None))
                        or not isinstance(receipt, dict)
                        or not self._restore_landed_proved(canonical, receipt)):
                    return CornerResult("queued", game=game, previous_game=previous,
                                        detail="restore再実行のreceiptとcleanupの照合待ちです")
                return self._terminalize_restore_failed_locked(state, game=game, previous=previous)
        except (GameSwitchBusyError, StateCorruptError):
            return CornerResult("queued", game=game, previous_game=previous,
                                detail="restore再実行のlockまたは証跡照合待ちです")

    def _recover_terminal_hanjuku_restore(self, state: dict[str, object]) -> CornerResult | None:
        """Restore the background once after a proven terminal source was released.

        Never relaunch the finished Hanjuku, rewrite its failed receipt, or
        replace another active game. The new capped start has a durable ID.
        """
        if not is_original(state.get("game")) or state.get("previous_game") != "sorengame":
            return None
        evidence = self._restore_failed_receipt(
            state, late_cleanup_proved=True, allow_unrecorded_source=True)
        if evidence is None:
            return None
        original, result, game, previous = evidence
        if original.get("status") != "failed" or result.get("error_code") != "rollback_failed":
            return None
        canonical, missing = self.store.canonical.load()
        if missing:
            return None
        source = self._restore_source_identity(canonical.get("previous"))
        record = state.get("terminal_restore")
        if record is None and canonical.get("phase") == "failed" and source is not None:
            if (source["game"] != game or canonical.get("active") is not None
                    or canonical.get("candidate") is not None or canonical.get("retiring")
                    or (canonical.get("last_result") or {}).get("request_id") != original["request_id"]):
                return None
            recovered = self.coordinator.recover(expected_snapshot=canonical)
            if recovered.status != "succeeded" or recovered.cleanup_pending:
                return CornerResult("failed", game=game, previous_game=previous,
                                    detail="terminal Hanjuku release was not confirmed")
        try:
            with self.store.transaction(blocking=False) as tx:
                canonical, missing = self.store.canonical.load()
                if record is None:
                    last = canonical.get("last_result") or {}
                    released = self._restore_source_identity(last.get("released_terminal"))
                    if (missing or canonical.get("phase") != "idle"
                            or any(canonical.get(k) for k in ("active", "previous", "candidate", "retiring"))
                            or last.get("operation") != "recover" or last.get("status") != "succeeded"
                            or last.get("restore_request_id") != original["request_id"]
                            or released is None or released["game"] != game
                            or (source is not None and released != source)):
                        return None
                    now = dt.datetime.now(dt.timezone.utc)
                    record = {"request_id": new_request_id(),
                              "restore_request_id": original["request_id"],
                              "released_runtime": released, "prepared_at": now.isoformat(),
                              "hard_deadline_at": (now + dt.timedelta(seconds=RESTORE_RECOVERY_TIMEOUT_S)).isoformat()}
                    state["terminal_restore"] = record
                    self._write_state(state)
                if not isinstance(record, dict) or set(record) != {
                        "request_id", "restore_request_id", "released_runtime", "prepared_at", "hard_deadline_at"}:
                    raise StateCorruptError("invalid terminal restore record")
                validate_request_id(record["request_id"])
                a = dt.datetime.fromisoformat(record["prepared_at"])
                b = dt.datetime.fromisoformat(record["hard_deadline_at"])
                released = self._restore_source_identity(record["released_runtime"])
                if (record["restore_request_id"] != original["request_id"]
                        or record["request_id"] in (original["request_id"], state.get("rotation_request_id"))
                        or released is None or released["game"] != game
                        or a.tzinfo is None or b.tzinfo is None
                        or b-a != dt.timedelta(seconds=RESTORE_RECOVERY_TIMEOUT_S)):
                    raise StateCorruptError("terminal restore binding differs")
                receipt = self.store.receipts.load(record["request_id"])
                if receipt is None:
                    last = canonical.get("last_result") or {}
                    if (canonical.get("phase") != "idle"
                            or any(canonical.get(k) for k in ("active", "previous", "candidate", "retiring"))
                            or last.get("operation") != "recover" or last.get("status") != "succeeded"
                            or last.get("restore_request_id") != original["request_id"]
                            or self._restore_source_identity(last.get("released_terminal")) != released):
                        raise StateCorruptError("terminal restore no longer owns idle")
                    tx.enqueue_request(record["request_id"], "start", previous, None,
                                       allow_boundary_timeout_extension=False,
                                       hard_deadline_at=record["hard_deadline_at"])
                else:
                    if (receipt.get("operation") != "start" or receipt.get("target") != previous
                            or receipt.get("hard_deadline_at") != record["hard_deadline_at"]
                            or receipt.get("allow_boundary_timeout_extension") is not False
                            or receipt.get("payload_hash") != _request_payload_hash(
                                "start", previous, {"_allow_boundary_timeout_extension": False})):
                        raise StateCorruptError("terminal restore receipt differs")
                    if receipt.get("status") in {"failed", "rolled_back"}:
                        return CornerResult("failed", game=game, previous_game=previous,
                                            detail="terminal restore already failed; not replayed")
            transition = self._invoke_coordinator(
                self.coordinator.start, previous, request_id=record["request_id"],
                timeout_s=RESTORE_RECOVERY_TIMEOUT_S, allow_boundary_timeout_extension=False)
            with self.store.lock(exclusive=False):
                canonical, missing = self.store.canonical.load()
                receipt = self.store.receipts.load(record["request_id"])
                landed = isinstance(receipt, dict) and self._succeeded_start_receipt_matches_active(
                    canonical, receipt, request_id=record["request_id"], target=previous)
                if (not missing and landed and receipt.get("result", {}).get("from_game") is None
                        and self._restore_canonical_clean(canonical)):
                    return self._terminalize_restore_failed_locked(state, game=game, previous=previous)
            return CornerResult("queued" if transition.status in PENDING_SWITCH_STATUSES else "failed",
                                game=game, previous_game=previous,
                                detail="terminal restore landing is not confirmed")
        except (GameSwitchBusyError, StateCorruptError, NameValidationError, TypeError, ValueError):
            return CornerResult("failed", game=game, previous_game=previous,
                                detail="terminal restore proof refused")

    def _drive_recorded_restore(self, state: dict[str, object]) -> CornerResult:
        """Replay the durable ``restoring`` finish through the recorded-request
        gate.  A crash between the ``restoring`` write and the restore switch
        leaves no automatic driver; the same recorded request is replayed here
        instead of inventing a new one.  On failure the durable state keeps a
        fixed ``last_error_code`` so diagnostics can name the blocking gate.

        The caller must hold ``self._locked()``.
        """
        request_id = state.get("rotation_request_id")
        if not isinstance(request_id, str) or not request_id:
            # A restore recorded before request-binding existed carries no
            # rotation_request_id. Refusing here wedges the row forever (the
            # caller never sees the detail), so mark it and let the finish
            # proceed fenced by the recorded switch_request_id and the
            # coordinator's expected_source check instead.
            state["last_error_code"] = "restoring-owner-unverified"
            self._write_state(state)
        else:
            try:
                self._verify_restoring_request(state, request_id)
            except Exception:
                latest = self._read_state()
                if latest.get("status") == "restoring":
                    latest["last_error_code"] = "restoring-request-unverified"
                    self._write_state(latest)
                raise
        try:
            self._ensure_runtime()
            result = self._finish_locked(state, self._local_now())
        except Exception:
            # _finish_locked already records its own failure when it reaches
            # its switch; only a pre-switch refusal needs the durable marker.
            latest = self._read_state()
            if latest.get("status") == "restoring":
                latest["last_error_code"] = "restoring-finish-unverified"
                self._write_state(latest)
            raise
        if result.status not in {"completed", "interrupted"}:
            # A queued/waiting finish leaves no marker; name the pend so the
            # wedge is diagnosable from diagnostics alone. The suffix is the
            # fixed CornerResult status so the exact pending gate is visible.
            latest = self._read_state()
            if latest.get("status") == "restoring":
                suffix = result.status if result.status in {
                    "queued", "waiting", "busy", "accepted",
                    "in_progress", "stopping", "switching",
                } else "unknown"
                latest["last_error_code"] = f"restoring-finish-{suffix}"
                self._write_state(latest)
        return result

    def recover_failed_restore(self) -> CornerResult:
        """Timer-safe subset of ``recover_failed``: restore recovery only (#2187).

        The common rotation timer may call this. Unlike the fixed operator
        entry it never terminalizes a prelaunch failure, never retries the
        general canonical-recovery path and never selects or starts a game: it
        only settles a proven terminal restore or replays the already recorded
        restore inside that record's own bounded deadline. The caller owns the
        attempt budget and backoff; this method is idempotent per record.

        A record parked at ``restoring`` is the same bounded replay: the
        rotation only ever sees the BUSY row and the legacy restoring retry
        tick is unreachable while rotation is enabled, so this entry drives
        the recorded finish instead of letting the slot wedge every corner.
        """

        with self._locked():
            state = self._read_state()
            if state.get("status") == "restoring":
                try:
                    return self._drive_recorded_restore(state)
                except Exception as exc:
                    return CornerResult("failed", game=state.get("game"),
                                        previous_game=state.get("previous_game"),
                                        detail=_safe_detail(exc))
            if not self._restore_failure_candidate(state):
                return CornerResult("noop", detail="not-a-restore-failure")
            terminal = self._recover_terminal_hanjuku_restore(state)
            if terminal is not None:
                return terminal
            adopted = self._settle_adopted_restore(state)
            if adopted is not None:
                return adopted
            restored = self._recover_restore_failed(state)
            if restored is not None:
                return restored
            return CornerResult("failed", game=state.get("game"),
                                previous_game=state.get("previous_game"),
                                detail="restore-recovery-unproven")

    def recover_failed(self) -> CornerResult:
        """Recover and retry one failed retro slot without selecting a new game.

        This is the fixed owner-only recovery entry point.  It never resets a
        live ``draining`` boundary, never touches an explicit
        ``recovery_required`` phase, and preserves the rotation history so a
        recovered slot cannot cause a duplicate selection inside 24 hours.

        A slot whose game switch failed *before* the corner started
        (``quiesce_failed`` or request ``timeout``, #1044/#1681) is
        terminalized as ``interrupted`` instead of being replayed: no
        canonical recovery is outstanding, and retrying would re-enter the
        same failed round boundary.  This is the only step
        that clears such a latch, and ``corner-rotation recover`` then commits
        the reservation.

        A slot that finished its matches but failed its restore switch
        (#1868/#1870) is settled from its durable terminal receipt: as
        ``interrupted`` when canonical already owns the previous game, or by
        replaying that recorded restore once when the rollback still owns the
        corner game.  Unproven evidence keeps the slot ``failed``.
        """

        now = self._local_now()
        with self._locked():
            state = self._read_state()
            # A slot the rotation already released (pinned proof the shared
            # slot is clear, retirement deferred) has nothing left to recover:
            # report noop so the fixed recovery entry can still reach
            # ``corner-rotation recover`` and clear the rotation latch, instead
            # of refusing on a row that is intentionally kept ``failed``.
            if state.get("status") == "failed" and isinstance(
                    state.get("released_settle_pending"), dict):
                return CornerResult("noop", game=state.get("game"),
                                    detail="already released by rotation")
            # Deliberately ahead of the recovery-required gate below: a
            # quiesce_failed slot is not a canonical-recovery failure, so the
            # retry path must not claim it.
            terminalized = self._terminalize_prelaunch_quiesce_failure(state)
            if terminalized is not None:
                return terminalized
            terminal_restore = self._recover_terminal_hanjuku_restore(state)
            if terminal_restore is not None:
                return terminal_restore
            # A corner that already finished can fail its restore switch
            # (#1868/#1870).  Settle that slot (or replay its recorded restore
            # once) before the canonical-recovery retry path below.
            adopted = self._settle_adopted_restore(state)
            if adopted is not None:
                return adopted
            restored = self._recover_restore_failed(state)
            if restored is not None:
                return restored
            # A crash between the durable ``restoring`` write and the restore
            # switch leaves no automatic path that finishes it: the common
            # rotation only sees the BUSY row and waits forever, and the
            # ``restoring`` retry tick is unreachable while rotation is
            # enabled.  Replaying the already recorded finish is the same
            # bounded operation the stop path performs, so the fixed operator
            # entry drives it here after the recorded-request gate proves the
            # restore still belongs to this corner.
            if state.get("status") == "restoring":
                return self._drive_recorded_restore(state)
            if not self._failed_state_is_recoverable(state):
                return CornerResult("noop", detail="failed-slot-not-recoverable")
            target = state.get("game")
            if not isinstance(target, str) or not target:
                return CornerResult("failed", detail="failed-slot-has-no-game")

            canonical, _missing = self.store.canonical.load()
            phase = canonical.get("phase")
            if phase == "draining":
                return CornerResult(
                    "queued",
                    game=target,
                    detail="試合終了境界の待機中です。期限前のdrainingには触れません",
                )
            if phase == "recovery_required":
                return CornerResult(
                    "noop",
                    game=target,
                    detail="canonical stateがrecovery_requiredのためcorner-side復旧はスキップします。rotation側で復旧可否を判定します",
                )
            if phase == "failed":
                recovered = self._recover_canonical_failure()
                if getattr(recovered, "status", None) != "succeeded":
                    detail = getattr(recovered, "detail", None) or "canonical failed状態を復旧できません"
                    return CornerResult("failed", game=target, detail=_safe_detail(detail))
                canonical, _missing = self.store.canonical.load()
                phase = canonical.get("phase")
            if phase not in {"idle", "ready"}:
                return CornerResult(
                    "queued",
                    game=target,
                    detail=f"canonical phase={phase!r} の完了を待っています",
                )

            extra_state: dict[str, object] = {}
            for key in ("rotation", "lottery", "daily_attempts"):
                value = state.get(key)
                if value is not None:
                    extra_state[key] = value
            rotation = extra_state.get("rotation")
            if isinstance(rotation, dict):
                rotation = dict(rotation)
                rotation["last_result"] = {
                    "result": "recovery-retry",
                    "game": target,
                    "at": now.isoformat(),
                }
                extra_state["rotation"] = rotation
            resumed, result = self._begin_locked(
                now,
                scheduled=True,
                target_override=target,
                extra_state=extra_state,
            )
        if result is not None:
            return result
        if resumed is None:
            return CornerResult("failed", game=target, detail="failed-slotの再開状態を作成できません")
        return self._wait_and_finish(resumed)

    def seal_dead_save(self, runtime_id: str) -> CornerResult:
        """Seal a dead runtime's finished manual save as its boundary.

        Operator-only companion of ``recover_runtime`` for the case where the
        runtime is already gone and canonical no longer owns it, so relaunching
        it is impossible: without the seal the newest progress can never be
        resumed ("Hanjuku reached boundary identity mismatch") and the corner
        would restart from an older chapter.  Every precondition — dead
        runtime, completed manual save request, newer complete checkpoint — is
        re-proved here; the caller only names the runtime.
        """
        from . import hanjuku_resume, hanjuku_run  # family: original-only
        from .retroarch_boundary import read_record
        state_dir = Path(self.g.state_dir)
        runtime = state_dir / 'runtimes' / validate_runtime_id(runtime_id)
        run = read_record(runtime / hanjuku_run.RUN_FILE)
        if not isinstance(run, dict) or not run:
            raise RetroCornerError('復旧対象runtimeにrun記録がありません')
        spec = RuntimeSpec.from_runtime(state_dir, dict(run, adapter=str(run.get('adapter') or 'retroarch')))
        adapter = make_coordinator_adapter(self.g, spec)
        sealed = hanjuku_resume.seal_dead_manual_save(
            self.g, spec.runtime_id, adapter=adapter)
        return CornerResult('completed', game='hanjuku-hero',  # family: original-only
                            detail=f"sealed {sealed['checkpoint']} ({sealed['bytes']} bytes)")

    def recover_runtime(self) -> CornerResult:
        """Relaunch a dead scripted runtime, then end the corner safely.

        Operator recovery for "hanjuku is active in canonical, the process is
        dead, and there is no terminal evidence" (Issue #1280): a crashed tmux
        server leaves nothing to observe, so every normal ending path refuses.
        This is the supported replacement for the ad-hoc relaunch script:

        1. verify the corner state and the canonical active runtime identity
           match the recorded bot identity (fail closed otherwise),
        2. rebuild the shared session/display (``cmd_up``), then re-run the
           runtime's own ``preflight`` / ``materialize_runtime`` /
           ``readiness`` contract so the recorded window is either already
           owned or recreated from scratch,
        3. end through the explicit operator stop path, which attempts a save
           and permits a forced unsaved stop when the save fails.

        The rotation latch is cleared afterwards with the existing
        ``corner-rotation-operator recover-failed`` operator step.
        """

        with self._tick_guard() as single:
            if not single:
                return CornerResult("queued", detail="already-running")
            with self._locked():
                state = self._read_state()
                if not self._scripted_hanjuku(state):
                    return CornerResult("noop", detail="not-a-scripted-corner")
                if state.get("status") not in {"active", "failed"}:
                    return CornerResult("noop", detail="not-recoverable")
                identity = state.get("bot_identity")
                game = state.get("game")
                identity_keys = {"game", "runtime_id", "generation", "lease_id"}
                canonical, _missing = self.store.canonical.load()
                active = canonical.get("active")
                if (
                    canonical.get("phase") != "ready"
                    or not isinstance(active, dict)
                    or not isinstance(identity, dict)
                    or set(identity) != identity_keys
                    or any(active.get(key) != identity.get(key) for key in identity_keys)
                    or identity.get("game") != game
                ):
                    raise RetroCornerError("復旧対象runtimeのidentityを確認できません")
            # Adapter calls can take seconds; the tick guard keeps a live
            # corner manager from racing this recovery.
            self._ensure_runtime()
            spec = RuntimeSpec.from_runtime(self.g.state_dir, active)
            adapter = make_coordinator_adapter(self.g, spec)
            deadline = time.monotonic() + RECOVER_RUNTIME_DEADLINE_S
            adapter.preflight(deadline, None)
            adapter.materialize_runtime(deadline, None)
            adapter.readiness(deadline, None)
            return self._stop_direct()

    def start(self) -> CornerResult:
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import run_manual
            return run_manual(self.g, self, self.config.games)
        return self._start_direct()

    def _start_direct(self) -> CornerResult:
        with self._locked():
            state, result = self._begin_locked(self._local_now(), scheduled=False)
        if result is not None:
            return result
        assert state is not None
        return self._wait_and_finish(state)

    def run_rotation(
        self, request_id: str, target: str | None = None, *, origin: str = "rotation"
    ) -> CornerResult:
        """Execute/replay one common rotation request, bypassing legacy calendars."""
        if origin not in {"rotation", "manual"}:
            raise RetroCornerError("rotation origin is invalid")
        with self._tick_guard() as single:
            if not single:
                return CornerResult("queued", detail="already-running")
            with self._locked():
                state = self._read_state()
                if state.get("rotation_request_id") == request_id:
                    status = state.get("status")
                    if status == "completed":
                        return self._state_result(state)
                    if status == "starting":
                        state, result = self._resume_queued_start_locked(state, self._local_now())
                        if result is not None:
                            return result
                    elif status == "restoring":
                        self._verify_restoring_request(state, request_id)
                        return self._finish_locked(state, self._local_now())
                    elif status != "active":
                        raise RetroCornerError("rotation execution requires recovery")
                    elif status == "active":
                        from .corner_ownership import verify_runtime
                        verify_runtime(self.store, state, state.get("game"))
                else:
                    if state.get("status") not in {"idle", "completed", "interrupted"}:
                        raise RetroCornerError("rotation execution owner mismatch")
                    state, result = self._begin_locked(
                        self._local_now(), scheduled=False, target_override=target,
                        extra_state={"rotation_request_id": request_id,
                                     "rotation_origin": origin, "switch_request_id": request_id},
                    )
                    if result is not None:
                        return result
            if state is None:
                raise RetroCornerError("rotation execution state missing")
            return self._wait_and_finish(state)

    def stop(self) -> CornerResult:
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import stop_manual
            return stop_manual(self.g, self, self._stop_direct, busy_callback=self._stop_direct)
        return self._stop_direct()

    def _prepare_resume_manual_save(self, state, request_id, expected_source):
        """Re-arm the manual save the RetroArch adapter consumes (docich#4250 (a)).

        A round_boundary timeout leaves the corner game active. The next switch
        would wait for terminal evidence again and time out the same way, so the
        boundary record never reaches reached and the corner stays unconfirmed.
        When canonical still retains exactly this source after such a cancelled
        boundary, write the manual save request for this switch request id: the
        adapter then performs the reviewed manual save instead of waiting.

        Returns True when the record was written. Any identity doubt leaves it
        absent (fail-closed): a wrong record would authorize the wrong stop.
        """
        if not self._scripted_hanjuku(state) or not isinstance(expected_source, dict):
            return False
        canonical, _missing = self.store.canonical.load()
        if canonical.get("phase") != "ready":
            return False
        active = canonical.get("active")
        keys = ("game", "runtime_id", "generation", "lease_id")
        if not isinstance(active, dict) or any(
                active.get(key) != expected_source.get(key) for key in keys):
            return False
        last = canonical.get("last_result")
        if (not isinstance(last, dict) or last.get("status") != "failed"
                or last.get("failure_phase") != "round_boundary"
                or last.get("boundary_cancelled") is not True):
            return False
        retained = last.get("retained_active")
        if (not isinstance(retained, dict)
                or any(retained.get(key) != active.get(key) for key in keys)):
            return False
        from .agent.fence import shared_section
        from .naming import runtime_directory
        from .retroarch_boundary import MANUAL_SAVE_FILE
        written = []

        def write():
            atomic_write_json(
                runtime_directory(self.g.state_dir, active["runtime_id"]) / MANUAL_SAVE_FILE,
                {**expected_source, "schema": 1, "request_id": request_id,
                 "allow_unsaved_stop": True})
            written.append(True)

        shared_section(self.g.state_dir, write)
        return bool(written)


    def _request_hanjuku_save(self, state: dict[str, object]) -> None:
        """Write the manual-save request that authorizes a Hanjuku stop.

        The caller must hold ``self._locked()`` (the lock is not re-entrant).
        This is the explicit operator-stop contract: the save request carries
        the same request id the restore switch will use, and
        ``allow_unsaved_stop`` only permits the stop when the save itself
        fails.  Natural endings and non-scripted games never opt in.

        A refusal raises before the caller can write ``restoring``.  The
        durable stop marker and the active owner are left untouched, so the
        operator can retry the stop instead of it being silently converted
        into an unsaved restore.
        """
        from .agent.fence import shared_section
        from .naming import runtime_directory
        from .retroarch_boundary import MANUAL_SAVE_FILE

        def request_save():
            canonical, _ = self.store.canonical.load()
            active = canonical.get("active") or {}
            expected = state.get("bot_identity")
            if (canonical.get("phase") != "ready" or not isinstance(expected, dict)
                    or active.get("game") != state.get("game")
                    or any(active.get(k) is None or active.get(k) != expected.get(k) for k in
                           ("game", "runtime_id", "generation", "lease_id"))):
                raise RetroCornerError("Hanjuku stop runtime identity is unverified")
            request_id = new_request_id()
            atomic_write_json(runtime_directory(self.g.state_dir, active["runtime_id"])
                              / MANUAL_SAVE_FILE,
                              {**expected, "schema": 1, "request_id": request_id,
                               "allow_unsaved_stop": True})
            state.update(status="active", switch_request_id=request_id,
                         manual_stop_requested=True)

        shared_section(self.g.state_dir, request_save)

    def _stop_direct(self) -> CornerResult:
        with self._locked():
            state = self._read_state()
            if self._scripted_hanjuku(state) and state.get("status") in {"active", "failed"}:
                # Explicit operator stop attempts a save, then permits an
                # unsaved stop on failure. Natural endings do not opt in.
                self._request_hanjuku_save(state)
            if state.get("status") not in {"active", "restoring"}:
                return CornerResult("noop", detail="not-active")
            self._ensure_runtime()
            return self._finish_locked(state, self._local_now())

    def tick(self) -> CornerResult:
        # Retry our durable result after a network failure, even after teardown.
        # Through the trampoline (#3838) so a deploy reaches this worker live.
        # tick_active also lets a legacy/no-rotation timer adopt a live run
        # whose corner observe loop never created the round (#4228).
        from . import hanjuku_hotload  # family: original-only
        prediction_module = hanjuku_hotload.module('hanjuku_predictions')
        prediction_tick = getattr(prediction_module, 'tick_active', None)
        if callable(prediction_tick):
            prediction_tick(self.g)
        else:
            prediction_module.tick(self.g)
        from .corner_catalog import rotation_enabled
        if rotation_enabled(self.g):
            from .corner_rotation import CornerRotationManager
            result = CornerRotationManager(self.g).tick()
            return CornerResult(result["status"], detail=result.get("reason"))
        with self._tick_guard() as single:
            if not single:
                return CornerResult("noop", detail="already-running")
            now = self._local_now()
            restoring = self._retry_restoring_tick(now)
            if restoring is not None:
                return restoring
            starting = self._retry_starting_tick(now)
            if starting is not None:
                return starting
            failed = self._retry_failed_tick(now)
            if failed is not None:
                return failed
            if getattr(self.config, "mode", "daily") == "rotation":
                return self._rotation_tick()
            if getattr(self.config, "mode", "daily") == "lottery":
                return self._lottery_tick()
            if self.config.require_program_boundary:
                return self._boundary_tick()
            return self._legacy_tick()

    def _boundary_tick(self) -> CornerResult:
        from .corner_boundary import CornerWaitExpired, program_slot
        now = self._local_now()
        if not self.config.enabled:
            return CornerResult("noop", detail="disabled")
        end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0)
        deadline = end_of_day.timestamp()
        # Phase 1: record/refresh the boundary request without owning the
        # program slot, so a corner waiting on its boundary never blocks
        # another corner that is already ready.
        requested_at = None
        wait_boundary = False
        with self._locked():
            state = self._read_state()
            status = state.get("status")
            if status not in ("active", "starting"):
                if status == "waiting" and state.get("date") != now.date().isoformat():
                    # A previous day's request that never reached a boundary
                    # (e.g. the tick was killed mid-wait). Never fire it late.
                    self._write_state(self._default_state())
                    return CornerResult("expired", detail="stale-request")
                if status != "waiting":
                    if now.hour < self.config.start_hour:
                        return CornerResult("noop", detail="outside-window")
                    if state.get("date") == now.date().isoformat() and status in TERMINAL_STATUSES:
                        daily = getattr(self.config, "daily_each_game", False)
                        attempted = set(
                            (state.get("daily_attempts") or {}).get(now.date().isoformat(), [])
                        )
                        if not daily or attempted >= set(self.config.games):
                            return CornerResult("noop", detail="already-ran-today")
                        # 日次モード: 同日の次のゲームへ。試行履歴を保持したまま
                        # waiting に戻し、_due_game が残りゲームを選べるようにする。
                        waiting = self._default_state()
                        waiting.update(
                            status="waiting",
                            date=state.get("date"),
                            requested_at=now.timestamp(),
                            daily_attempts=state.get("daily_attempts") or {},
                        )
                        self._write_state(waiting)
                        state = waiting
                    else:
                        state = self._default_state()
                        state.update(status="waiting", date=now.date().isoformat(), requested_at=now.timestamp())
                        self._write_state(state)
                requested_at = state.get("requested_at")
                if isinstance(requested_at, bool) or not isinstance(requested_at, (int, float)):
                    requested_at = now.timestamp()
                    state["requested_at"] = requested_at
                    self._write_state(state)
                wait_boundary = True
        try:
            with program_slot(
                self.g,
                self.state_path,
                requested_at=requested_at if requested_at is not None else now.timestamp(),
                wait_deadline_ts=deadline,
                wait_boundary=wait_boundary,
                sleep=self._sleep,
                now=lambda: self._local_now().timestamp(),
            ) as root:
                return self._boundary_tick_locked(now, root)
        except CornerWaitExpired:
            return CornerResult("expired", detail="program-wait-expired")

    def _boundary_tick_locked(self, now, root) -> CornerResult:
        with self._locked():
            state = self._read_state()
            if state.get("status") == "starting":
                current = self._active_game_reader()
                if current not in (state.get("previous_game"), state.get("game")):
                    state.update(status="interrupted", completed_at=self._local_now().isoformat())
                    self._write_state(state)
                    return self._state_result(state)
                request_id = state.get("switch_request_id")
                if not isinstance(request_id, str):
                    request_id = new_request_id()
                    state["switch_request_id"] = request_id
                transition = self._transition_to(
                    current, state["game"], request_id=request_id
                )
                if getattr(transition, "status", None) in PENDING_SWITCH_STATUSES:
                    state["switch_status"] = getattr(transition, "status", "queued")
                    self._write_state(state)
                    return CornerResult(
                        "queued",
                        game=state.get("game") if isinstance(state.get("game"), str) else None,
                        previous_game=(
                            state.get("previous_game")
                            if isinstance(state.get("previous_game"), str)
                            else None
                        ),
                        detail=getattr(transition, "detail", None)
                        or "ゲーム切替キューで順番待ちです",
                    )
                started = self._local_now()
                state.pop("switch_request_id", None)
                state.pop("switch_status", None)
                state.pop("start_failure_code", None)
                state.update(status="active", started_at=started.isoformat(),
                             ends_at=(started + dt.timedelta(minutes=self.config.duration_minutes)).isoformat())
                self._announce_start_locked(state)
                self._write_state(state)
            if state.get("status") == "active":
                active = state
            else:
                active = None
        if active is not None:
            return self._wait_and_finish(active)
        with self._locked():
            active, result = self._begin_locked(self._local_now(), scheduled=True)
            if active is not None:
                active["date"] = state["date"]
                self._write_state(active)
        return result if result is not None else self._wait_and_finish(active)

    # ---- 毎時抽選モード -------------------------------------------------------

    @staticmethod
    def _required_executables(game) -> list[str]:
        raw = game.raw.get("retro_corner", {}) if isinstance(game.raw, dict) else {}
        required = raw.get("requires", []) if isinstance(raw, dict) else []
        return [r for r in required if isinstance(r, str) and r] if isinstance(required, list) else []

    @staticmethod
    def _executable_exists(path: str) -> bool:
        if "/" in path:
            return os.path.isfile(path) and os.access(path, os.X_OK)
        return shutil.which(path) is not None

    def _retroarch_ready(self, game) -> bool:
        """Check the local runtime prerequisites for a RetroArch corner.

        ROMs are intentionally outside Git, so a checkout can pass config
        validation while remaining ineligible.  Resolve the ROM/core and the
        same helper binaries used by ``RetroArchCoordinatorAdapter.preflight``
        before including the game in the random candidate set.
        """
        from .adapters.retroarch import resolve_core, resolve_rom

        resolve_rom(self.g, game)
        resolve_core(game)
        required = self._required_executables(game)
        for binary in ("dbus-run-session", "retroarch"):
            if binary not in required:
                required.append(binary)
        if self.g.display.viewport_width > 0:
            for binary in ("Xvfb", "ffplay", "xdotool"):
                if binary not in required:
                    required.append(binary)
        return all(self._executable_exists(path) for path in required)

    def _browser_ready(self, game) -> bool:
        """Check the local runtime prerequisites for a browser game corner."""
        from .adapters.browser import validate_browser_preflight

        validate_browser_preflight(game)
        browser = game.raw.get("browser", {}) if isinstance(game.raw, dict) else {}
        if (isinstance(browser, dict) and browser.get("use_viewport") is True
                and (self.g.display.viewport_width <= 0 or self.g.display.viewport_height <= 0)):
            raise RetroCornerError("browser use_viewport には正の display viewport が必要です")
        required = self._required_executables(game)
        for binary in ("ffmpeg", "xdotool"):
            if binary not in required:
                required.append(binary)
        return all(self._executable_exists(path) for path in required)

    def _playable_games(self) -> list[str]:
        """設定と実行環境が揃ったゲームだけを抽選候補にする。

        Fixed single-game managers (nethack/soren91) now validate the exact
        target instead of swallowing a signature mismatch, so a healthy one
        returns ``["nethack"]`` / ``["soren91"]`` rather than the old silent
        ``[]`` (#998). ``[]`` still means "nothing validated", never "no
        games configured".
        """
        playable = []
        for name in self.config.games:
            try:
                self._validate_games([name])
                game = load_game(self.g, name)
                if game.adapter == "retroarch":
                    ready = self._retroarch_ready(game)
                elif game.adapter == "browser":
                    ready = self._browser_ready(game)
                else:
                    ready = all(
                        self._executable_exists(path)
                        for path in self._required_executables(game)
                    )
            except Exception:
                # 1つの壊れたゲーム設定で抽選 tick 全体を落とさず、遊べないものとして除外する。
                continue
            if ready:
                playable.append(name)
        return playable

    def _lottery_pick(self, state: dict[str, object]) -> str | None:
        candidates = self._playable_games()
        if getattr(self.config, "lottery_avoid_repeat", True) and len(candidates) > 1:
            candidates = [name for name in candidates if name != state.get("game")] or candidates
        return self._rng.choice(candidates) if candidates else None

    def _rotation_interval_seconds(self) -> float:
        """Return the rolling slot interval derived from the current game count."""
        return float(self.config.rotation_period_hours) * 3600.0 / len(self.config.games)

    def _rotation_datetime(self, value: object) -> dt.datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = dt.datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self.tz)
        return parsed.astimezone(self.tz)

    def _rotation_history(self, rotation: dict[str, object], now: dt.datetime) -> list[dict[str, str]]:
        """Keep only selections that still participate in the rolling cooldown."""
        raw_history = rotation.get("selection_history")
        if not isinstance(raw_history, list):
            return []
        cutoff = now - dt.timedelta(hours=float(self.config.rotation_period_hours))
        history: list[dict[str, str]] = []
        for raw in raw_history:
            if not isinstance(raw, dict):
                continue
            game = raw.get("game")
            selected_at = self._rotation_datetime(raw.get("selected_at"))
            if not isinstance(game, str) or game not in self.config.games or selected_at is None:
                continue
            # Exactly 24 hours old is eligible again; only a strictly newer
            # selection blocks the game.
            if selected_at > cutoff:
                history.append({"game": game, "selected_at": selected_at.isoformat()})
        history.sort(key=lambda item: item["selected_at"])
        return history

    def _rotation_state(self, state: dict[str, object], now: dt.datetime) -> tuple[dict[str, object], bool]:
        """Load/migrate the persisted rolling schedule without losing history."""
        raw = state.get("rotation")
        raw_rotation = raw if isinstance(raw, dict) else {}
        interval_seconds = self._rotation_interval_seconds()
        history = self._rotation_history(raw_rotation, now)
        configured_games = list(self.config.games)
        try:
            old_interval = float(raw_rotation.get("interval_seconds"))
        except (TypeError, ValueError):
            old_interval = 0.0
        games_changed = raw_rotation.get("games") != configured_games
        interval_changed = abs(old_interval - interval_seconds) > 0.5
        reset_schedule = not raw_rotation or games_changed or interval_changed

        rotation = dict(raw_rotation)
        rotation.update(
            {
                "period_hours": float(self.config.rotation_period_hours),
                "interval_seconds": interval_seconds,
                "games": configured_games,
                "selection_history": history,
            }
        )
        anchor = self._rotation_datetime(rotation.get("anchor_at"))
        next_due = self._rotation_datetime(rotation.get("next_due_at"))
        if reset_schedule or anchor is None or next_due is None:
            rotation["anchor_at"] = now.isoformat()
            rotation["next_due_at"] = now.isoformat()
            rotation.pop("pending", None)
        else:
            rotation["anchor_at"] = anchor.isoformat()
            rotation["next_due_at"] = next_due.isoformat()

        pending = rotation.get("pending")
        if isinstance(pending, dict):
            pending_game = pending.get("game")
            pending_at = self._rotation_datetime(pending.get("selected_at"))
            pending_deadline = self._rotation_datetime(pending.get("deadline_at"))
            queued = pending.get("queued") is True or pending_deadline is None
            if (
                not isinstance(pending_game, str)
                or pending_game not in configured_games
                or pending_at is None
            ):
                rotation.pop("pending", None)
            elif queued:
                rotation["pending"] = {
                    "game": pending_game,
                    "selected_at": pending_at.isoformat(),
                    "queued": True,
                }
            elif now >= pending_deadline:
                # A selected slot is never discarded merely because its
                # boundary/program wait window elapsed.  It remains the FIFO
                # item for the next tick, which receives a fresh wait window.
                rotation["pending"] = {
                    "game": pending_game,
                    "selected_at": pending_at.isoformat(),
                    "queued": True,
                }
            else:
                rotation["pending"] = {
                    "game": pending_game,
                    "selected_at": pending_at.isoformat(),
                    "deadline_at": pending_deadline.isoformat(),
                }
        changed = rotation != raw_rotation
        return rotation, changed

    def _rotation_candidates(self, rotation: dict[str, object], now: dt.datetime) -> list[str]:
        recent = {
            item["game"]
            for item in self._rotation_history(rotation, now)
            if isinstance(item.get("game"), str)
        }
        return [game for game in self._playable_games() if game not in recent]

    def _rotation_pick(self, rotation: dict[str, object], now: dt.datetime) -> str | None:
        candidates = self._rotation_candidates(rotation, now)
        return self._rng.choice(candidates) if candidates else None

    def _rotation_fixed_slot_windows(
        self, now: dt.datetime
    ) -> list[tuple[dt.datetime, dt.datetime, str]]:
        """Return enabled fixed-corner windows around ``now``.

        The fixed corners are configured outside ``[retro_corner]`` and do not
        share the retro manager's dataclass. Read their scheduling contract
        from the selected profile so a rolling slot does not assume the live
        hours in source code. A malformed enabled fixed corner fails closed.
        """
        raw = _raw_config(self.g)
        windows: list[tuple[dt.datetime, dt.datetime, str]] = []
        for section_name in FIXED_CORNER_SECTIONS:
            section = raw.get(section_name)
            if not isinstance(section, dict) or section.get("enabled") is not True:
                continue

            start_hour = section.get("start_hour")
            duration_minutes = section.get("duration_minutes")
            if type(start_hour) is not int or not 0 <= start_hour <= 23:
                raise RetroCornerError(f"{section_name}.start_hour が不正です")
            if duration_minutes is None:
                # Duration-less fixed corners (the content-driven PAPER corner)
                # have no statically reservable window. They are protected by
                # the runtime program-slot exclusivity instead, so a due
                # rotation may start and the duration-less corner waits.
                continue
            if type(duration_minutes) is not int or not 1 <= duration_minutes <= 720:
                raise RetroCornerError(f"{section_name}.duration_minutes が不正です")

            timezone_name = section.get("timezone", self.config.timezone)
            if not isinstance(timezone_name, str) or not timezone_name.strip():
                raise RetroCornerError(f"{section_name}.timezone が不正です")
            try:
                fixed_tz = ZoneInfo(timezone_name)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise RetroCornerError(f"{section_name}.timezone が不正です") from exc

            weekdays_raw = section.get("weekdays")
            if weekdays_raw is None or weekdays_raw == []:
                weekdays: set[int] | None = None
            elif (
                isinstance(weekdays_raw, list)
                and all(type(day) is int and 0 <= day <= 6 for day in weekdays_raw)
            ):
                weekdays = set(weekdays_raw)
            else:
                raise RetroCornerError(f"{section_name}.weekdays が不正です")

            fixed_now = now.astimezone(fixed_tz)
            # A weekday-restricted fixed corner can be seven days away. The
            # extra day also covers an active window that crossed midnight.
            for day_offset in range(-1, 9):
                day = fixed_now.date() + dt.timedelta(days=day_offset)
                if weekdays is not None and day.weekday() not in weekdays:
                    continue
                start_local = dt.datetime.combine(
                    day, dt.time(hour=start_hour), tzinfo=fixed_tz
                )
                end_local = start_local + dt.timedelta(minutes=duration_minutes)
                start = start_local.astimezone(self.tz)
                end = end_local.astimezone(self.tz)
                if end > now:
                    windows.append((start, end, section_name))
        return sorted(windows, key=lambda item: item[0])

    def _rotation_fixed_slot_guard(self, now: dt.datetime) -> str | None:
        """Defer a due rotation that could overlap an imminent fixed slot.

        The rotation may wait for ``rotation_wait_minutes`` before acquiring
        the program slot, then holds it through its configured duration. The
        worst-case end therefore gets a five-minute handoff buffer before the
        next fixed corner's start. Once a fixed window is active, defer as
        well; the existing other-corner check handles unrelated busy owners.
        """
        latest_end = now + dt.timedelta(
            minutes=self.config.rotation_wait_minutes + self.config.duration_minutes
        )
        buffer = dt.timedelta(minutes=ROTATION_FIXED_SLOT_BUFFER_MINUTES)
        for start, end, section_name in self._rotation_fixed_slot_windows(now):
            if start <= now < end:
                return f"fixed-slot-active:{section_name}"
            if start > now:
                if latest_end > start - buffer:
                    return f"fixed-slot-imminent:{section_name}"
                # Windows are sorted, so later fixed starts have more room.
                return None
        return None

    def _rotation_cancel_pending(self, game: str, reason: str) -> None:
        with self._locked():
            state = self._read_state()
            rotation, _changed = self._rotation_state(state, self._local_now())
            pending = rotation.get("pending")
            if isinstance(pending, dict) and pending.get("game") == game:
                if reason == "wait-expired":
                    pending = dict(pending)
                    pending.pop("deadline_at", None)
                    pending["queued"] = True
                    rotation["pending"] = pending
                    result = "queued"
                else:
                    rotation.pop("pending", None)
                    result = "cancelled"
                rotation["last_result"] = {
                    "result": result,
                    "reason": reason,
                    "game": game,
                    "at": self._local_now().isoformat(),
                }
                state["rotation"] = rotation
                self._write_state(state)

    def _rotation_run(self, game: str) -> CornerResult:
        now = self._local_now()
        with self._locked():
            state = self._read_state()
            rotation, _changed = self._rotation_state(state, now)
            pending = rotation.get("pending")
            if not isinstance(pending, dict) or pending.get("game") != game:
                return CornerResult("noop", detail="rotation-selection-lost")
            selected_at = self._rotation_datetime(pending.get("selected_at")) or now
            history = self._rotation_history(rotation, now)
            history.append({"game": game, "selected_at": selected_at.isoformat()})
            rotation["selection_history"] = self._rotation_history(
                {"selection_history": history}, now
            )
            rotation.pop("pending", None)
            rotation["next_due_at"] = (
                selected_at + dt.timedelta(seconds=self._rotation_interval_seconds())
            ).isoformat()
            rotation["last_selected"] = {"game": game, "at": selected_at.isoformat()}
            rotation["last_result"] = {
                "result": "fire",
                "game": game,
                "at": selected_at.isoformat(),
            }
            state["rotation"] = rotation
            # Reserve the selection before the coordinator transition. A
            # failed transition must not immediately retry the same game.
            self._write_state(state)
            state, result = self._begin_locked(
                now,
                scheduled=True,
                target_override=game,
                extra_state={"rotation": rotation},
            )
        if result is not None:
            return result
        assert state is not None
        return self._wait_and_finish(state)

    def _rotation_tick(self) -> CornerResult:
        """Run one rolling slot every 24/N hours with a 24-hour per-game cooldown."""
        from .corner_boundary import CornerWaitExpired, program_slot

        cfg = self.config
        now = self._local_now()
        if not cfg.enabled:
            return CornerResult("noop", detail="disabled")

        game: str | None = None
        deadline_ts: float | None = None
        resume_state: dict[str, object] | None = None
        with self._locked():
            self._reconcile_stale_locked(now)
            state = self._read_state()
            status = state.get("status")
            if status == "active":
                repaired = self._repair_active_agent(state)
                if repaired is False:
                    return CornerResult("noop", game=state.get("game"), detail="agent-repair-failed")
                return CornerResult("noop", detail="already-active")
            if status == "starting":
                if isinstance(state.get("switch_request_id"), str):
                    resumed, resume_result = self._resume_queued_start_locked(state, now)
                    if resume_result is not None:
                        return resume_result
                    resume_state = resumed
                elif not self._lottery_starting_is_stale(state, now):
                    return CornerResult("noop", detail="already-starting")
                elif resume_state is None:
                    state.update(status="interrupted", completed_at=now.isoformat())

            if resume_state is not None:
                state = resume_state

            rotation, changed = self._rotation_state(state, now)
            pending = rotation.get("pending")
            if isinstance(pending, dict):
                pending_game = pending.get("game")
                pending_deadline = self._rotation_datetime(pending.get("deadline_at"))
                if isinstance(pending_game, str) and (
                    pending.get("queued") is True
                    or (pending_deadline is not None and now < pending_deadline)
                ):
                    game = pending_game
                    if pending.get("queued") is True or pending_deadline is None:
                        deadline = now + dt.timedelta(minutes=cfg.rotation_wait_minutes)
                        rotation["pending"] = {
                            "game": pending_game,
                            "selected_at": pending.get("selected_at", now.isoformat()),
                            "deadline_at": deadline.isoformat(),
                        }
                        deadline_ts = deadline.timestamp()
                    else:
                        deadline_ts = pending_deadline.timestamp()

            if game is None and resume_state is None:
                next_due = self._rotation_datetime(rotation.get("next_due_at"))
                if next_due is None or now < next_due:
                    state["rotation"] = rotation
                    if changed:
                        self._write_state(state)
                    return CornerResult("noop", detail="rotation-not-due")
                fixed_guard = self._rotation_fixed_slot_guard(now)
                if fixed_guard is not None:
                    state["rotation"] = rotation
                    if changed:
                        self._write_state(state)
                    return CornerResult("noop", detail=f"rotation-deferred:{fixed_guard}")
                game = self._rotation_pick(rotation, now)
                if game is None:
                    rotation["last_result"] = {
                        "result": "cancelled",
                        "reason": "no-game-past-cooldown",
                        "at": now.isoformat(),
                    }
                    state["rotation"] = rotation
                    self._write_state(state)
                    return CornerResult("noop", detail="rotation-no-eligible-game")
                busy = self._other_corner_busy()
                if busy is not None:
                    rotation["pending"] = {
                        "game": game,
                        "selected_at": now.isoformat(),
                        "queued": True,
                    }
                    rotation["last_result"] = {
                        "result": "queued",
                        "game": game,
                        "reason": busy,
                        "at": now.isoformat(),
                    }
                    state["rotation"] = rotation
                    self._write_state(state)
                    return CornerResult("queued", game=game, detail=f"rotation-queued:{busy}")
                deadline = now + dt.timedelta(minutes=cfg.rotation_wait_minutes)
                rotation["pending"] = {
                    "game": game,
                    "selected_at": now.isoformat(),
                    "deadline_at": deadline.isoformat(),
                }
                rotation["last_result"] = {
                    "result": "selected",
                    "game": game,
                    "at": now.isoformat(),
                }
                deadline_ts = deadline.timestamp()

            state["rotation"] = rotation
            self._write_state(state)

        if resume_state is not None:
            return self._wait_and_finish(resume_state)

        assert game is not None
        requested_at = now.timestamp()
        try:
            if cfg.require_program_boundary:
                with program_slot(
                    self.g,
                    self.state_path,
                    requested_at=requested_at,
                    wait_deadline_ts=deadline_ts if deadline_ts is not None else requested_at,
                    wait_boundary=True,
                    sleep=self._sleep,
                    now=lambda: self._local_now().timestamp(),
                ):
                    return self._rotation_run(game)
            return self._rotation_run(game)
        except CornerWaitExpired:
            self._rotation_cancel_pending(game, "wait-expired")
            return CornerResult("queued", game=game, detail="rotation-queued:wait-expired")

    def _other_corner_busy(self, *, include_game_switch: bool = False) -> str | None:
        """Return only another corner's program-slot ownership.

        A game-switch drain is handled by GameSwitchCoordinator's durable
        request queue; treating it as a lottery cancellation here would lose
        the selected slot before the queue can consume it.
        """
        from .corner_boundary import other_corner_busy

        if include_game_switch:
            try:
                self._active_game_reader()
            except RetroCornerError:
                return "game-switch-in-progress"
        return other_corner_busy(self.g, self.state_path, now=self._local_now().timestamp())

    def _lottery_starting_is_stale(self, state: dict[str, object], now: dt.datetime) -> bool:
        try:
            started = dt.datetime.fromisoformat(str(state.get("started_at")))
        except (TypeError, ValueError):
            return True
        if started.tzinfo is None:
            started = started.replace(tzinfo=self.tz)
        return now - started > dt.timedelta(minutes=STARTING_STALE_MINUTES)

    def _record_lottery(self, record: dict[str, object]) -> None:
        with self._locked():
            state = self._read_state()
            state["lottery"] = record
            self._write_state(state)

    def _lottery_tick(self) -> CornerResult:
        """毎時1回、確率で発火を抽選する。

        当たれば遊べるゲームを無作為に選び、target_matches 試合 (上限 duration_minutes) 遊んで
        元のゲームへ戻る。他コーナーが進行中/待機中なら抽選そのものを取りやめる (待たない)。
        抽選結果は発火前に state へ記録するので、tick の再起動・重複で同じ時に引き直さない。
        抽選は毎正時に起動する固定枠のコーナーが先に枠を取れるよう lottery_minute 分に行う。
        """
        from .corner_boundary import CornerWaitExpired, program_slot

        cfg = self.config
        now = self._local_now()
        if not cfg.enabled:
            return CornerResult("noop", detail="disabled")
        slot = now.strftime("%Y-%m-%dT%H")
        with self._locked():
            self._reconcile_stale_locked(now)
            state = self._read_state()
            status = state.get("status")
            if status == "active":
                return CornerResult("noop", detail="already-active")
            if status == "starting":
                if not self._lottery_starting_is_stale(state, now):
                    return CornerResult("noop", detail="already-starting")
                state.update(status="interrupted", completed_at=now.isoformat())
            drawn = state.get("lottery")
            if isinstance(drawn, dict) and drawn.get("slot") == slot:
                return CornerResult("noop", detail="already-drawn")
            if not cfg.lottery_minute <= now.minute < cfg.lottery_minute + LOTTERY_DRAW_WINDOW_MINUTES:
                return CornerResult("noop", detail="outside-window")

            record: dict[str, object] = {
                "slot": slot,
                "at": now.isoformat(),
                "probability": cfg.lottery_probability,
            }
            game: str | None = None
            busy = self._other_corner_busy(include_game_switch=True)
            if busy is not None:
                record.update(result="cancelled", reason=busy)
            else:
                roll = self._rng.random()
                record["roll"] = round(roll, 6)
                if roll >= cfg.lottery_probability:
                    record.update(result="miss")
                else:
                    game = self._lottery_pick(state)
                    if game is None:
                        record.update(result="cancelled", reason="no-playable-game")
                    else:
                        record.update(result="fire", game=game)
            state["lottery"] = record
            self._write_state(state)
        if game is None:
            reason = record.get("reason")
            return CornerResult(
                "noop", detail=f"lottery-{record['result']}" + (f":{reason}" if reason else "")
            )

        deadline = now.timestamp() + cfg.lottery_wait_minutes * 60
        try:
            if cfg.require_program_boundary:
                with program_slot(
                    self.g,
                    self.state_path,
                    requested_at=now.timestamp(),
                    wait_deadline_ts=deadline,
                    wait_boundary=True,
                    sleep=self._sleep,
                    now=lambda: self._local_now().timestamp(),
                ):
                    return self._lottery_run(game, record)
            return self._lottery_run(game, record)
        except CornerWaitExpired:
            # 境界/枠の待ちが上限を超えた = 他が塞いでいる。実行せず取りやめる。
            self._record_lottery({**record, "result": "cancelled", "reason": "wait-expired"})
            return CornerResult("noop", detail="lottery-cancelled:wait-expired")

    def _lottery_run(self, game: str, record: dict[str, object]) -> CornerResult:
        with self._locked():
            state, result = self._begin_locked(
                self._local_now(), scheduled=True, target_override=game, extra_state={"lottery": record}
            )
        if result is not None:
            return result
        assert state is not None
        return self._wait_and_finish(state)

    def _legacy_tick(self) -> CornerResult:
        now = self._local_now()
        if not self.config.enabled or now.hour != self.config.start_hour:
            with self._locked():
                self._reconcile_stale_locked(now)
            return CornerResult("noop", detail="outside-window")
        with self._locked():
            state, result = self._begin_locked(now, scheduled=True)
        if result is not None:
            return result
        assert state is not None
        return self._wait_and_finish(state)

    def status(self) -> dict[str, object]:
        with self._locked():
            return self._read_state()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docich retro-corner")
    parser.add_argument("--config", metavar="PATH")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tick")
    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser(
        "recover-failed",
        help="canonical failed後のレトロ枠を安全に復旧し、同じゲームを再試行する",
    )
    seal = sub.add_parser(
        "seal-dead-save",
        help="消滅したruntimeの完了済み手動セーブを境界として確定する（復旧専用）",
    )
    seal.add_argument("--runtime-id", required=True)
    sub.add_parser(
        "recover-runtime",
        help="死んだscripted runtimeを正規手順で再起動し、セーブを試みた停止でコーナーを終了する",
    )
    status = sub.add_parser("status")
    status.add_argument("--json", action="store_true")
    once = sub.add_parser("improve-once")
    once.add_argument("--date", required=True, help="対象コーナー日 (YYYY-MM-DD)")
    once.add_argument("--game", default=None, help="終了したコーナーのゲーム (既定は日付から選択)")
    once.add_argument("--started-at", type=float, default=None,
                      help="確定済みコーナー開始 epoch秒 (queue dispatch用)")
    once.add_argument("--ends-at", type=float, default=None,
                      help="確定済みコーナー終了予定 epoch秒")
    once.add_argument("--request-id", default=None,
                      help="完了したコーナーのrequest ID (queue dispatch用)")
    once.add_argument("--agents", default=None, help="LLM委任先 (既定は設定値)")
    once.add_argument("--matches", type=int, default=None)
    once.add_argument("--margin-pct", type=float, default=None)
    once.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config_path = Path(args.config) if args.config else None
    try:
        g = load_global(_repo_root(), config_path)
        manager = RetroCornerManager(g)
        if args.command == "status":
            state = manager.status()
            if args.json:
                print(json.dumps(state, ensure_ascii=False, separators=(",", ":")))
            else:
                print(
                    "retro-corner: "
                    f"status={state.get('status')} game={state.get('game')} "
                    f"previous={state.get('previous_game')} ends_at={state.get('ends_at')}"
                )
            return 0
        if args.command == "improve-once":
            from .corner_improve import CornerImproveError
            started_at = getattr(args, "started_at", None)
            ends_at = getattr(args, "ends_at", None)
            if (started_at is None) != (ends_at is None):
                raise RetroCornerError("--started-at と --ends-at は同時に指定してください")
            window = (started_at, ends_at) if started_at is not None else None
            try:
                summary = manager.improve_once(
                    args.date, agents=args.agents, matches=args.matches,
                    margin_pct=args.margin_pct, dry_run=args.dry_run,
                    game=getattr(args, "game", None),
                    window=window,
                    request_id=getattr(args, "request_id", None),
                )
            except CornerImproveError as exc:
                print(f"docich: エラー: {exc}", file=sys.stderr)
                return 2
            print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
            return 0
        method_name = {
            "recover-failed": "recover_failed",
            "recover-runtime": "recover_runtime",
            "seal-dead-save": "seal_dead_save",
        }.get(args.command, args.command)
        result = (manager.seal_dead_save(args.runtime_id)
                  if args.command == "seal-dead-save" else getattr(manager, method_name)())
        print(
            json.dumps(
                {
                    "status": result.status,
                    "game": result.game,
                    "previous_game": result.previous_game,
                    "detail": result.detail,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 0
    except (ConfigError, RetroCornerError, RuntimeError) as exc:
        print(f"docich: エラー: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
