"""ADR 0009 §5.1/§6 段階 4: sorengame バックグラウンド yield モードの決定レイヤー。

コーナー開始時に sorengame を「停止」する代わりに「配信面の明け渡し（yield）」
へ移行するかどうかを決定する純粋な意思決定層。配信面の実際の制御
（broadcast_yield_control.sh の activate/deactivate と、game_switch の
drain スキップ配線）は別レイヤーで行い、このモジュールは入力から
決定だけを返す。

設計上の不変条件（ADR 0009 §4 / owner 指示 2026-12-20）:

- 既定 OFF: フラグ未設定では全コーナー legacy（従来どおり停止）を返す。
  既定運用の挙動は一切変わらない。
- fail-closed: allowlist に無いコーナー、pip_mode が不明、設定が壊れている
  場合はすべて legacy に倒す。pip_mode の既定は hidden。
- soren91 は allowlist に書かれても強制拒否する。ADR 0009 で明示除外と
  定められた対象であり、設定ミスで yield 化されてはいけない。soren91 を
  表示するコーナー id ``meriken``（adapter=meriken, game=soren91）も同じく
  強制拒否する。
- yield 中に sorengame が再起動しても配信面・X11 フォーカスを奪わない
  契約は、実行レイヤーが引き継ぐ不変条件として decision に carry する
  （``must_not_steal_focus`` は常に True。呼び出し側が反しないための目印）。

pip_mode の 2 系統契約（ADR 0009 §5.4 / 段階 3）:

- 共通オーバーレイ可視系のコーナー（adapter が game/text_game/nethack の
  ゲーム矩形系）でのみ ``pip_mode = show`` + ``pip_rect`` が許可される。
- 1280x720 フルスクリーン系（weather・jiji-news 等の view コーナー）は
  共通オーバーレイが全面で覆われるため PiP の配置先が存在せず、
  ``show`` を設定しても hidden へ縮退する（fail-closed。yield 自体は行う）。
- adapter が不明（catalog から引けない）なら show は成立させない。
  「分からないものは表示しない」が配置事故の最も安全な側だからである。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Mapping

# ADR 0009: soren91 は yield 対象から明示除外（owner 指示で触れない）。
# allowlist に書かれても拒否する。コーナー id "soren91" に加え、soren91 を
# 表示するコーナー id "meriken"（adapter=meriken, game=soren91）も除外する。
HARD_EXCLUDED_CORNERS = frozenset({"soren91", "meriken"})

PIP_MODES = frozenset({"hidden", "show"})
DEFAULT_PIP_MODE = "hidden"

# 共通オーバーレイ可視系（960x540 ゲーム矩形＋共有レール）の adapter。
# これ以外（view 系フルスクリーンコーナー）は共通オーバーレイが全面で
# 覆われるため、右レールの PiP スロットは配信に出ない。meriken は soren91
# 自身で HARD_EXCLUDED なのでここには含めない。paper は game="paper-view"
# の view 描画で矩形系ではないため含めない（live_eligible=false でもある）。
OVERLAY_VISIBLE_ADAPTERS = frozenset({"game", "text_game", "nethack"})

# 共通オーバーレイ可視系コーナーの既定 allowlist（owner 指示 2026-12-20:
# PiP 対象を矩形系コーナーへ拡大）。env 未設定でもコード管理の既定として
# 効き、SOREN_YIELD_CORNER_ALLOWLIST の各エントリがコーナー単位で上書きする。
# フルスクリーン系（adapter が weather/jiji_news/yoso/doushi/puyo/trpg/
# mystery/lawsim/kenbun/newcorner/research_paper/ai_civ_observer/paper/
# tsuitate/meriken の view コーナー）は共通オーバーレイが全面で覆われて
# PiP の配置先が無いため、ここには入れない（allowlist 外 = legacy の
# fail-closed。show を env で指定しても adapter 判定で hidden に縮退する）。
# soren91/meriken は ADR 0009 の明示除外で、HARD_EXCLUDED が強制拒否する。
# 既存の hanjuku-hero 設定（256x144@(992,560) 余白付き）は明示的に維持する。
DEFAULT_CORNER_ALLOWLIST: Mapping[str, object] = {
    "text-game": "show",
    "nethack": "show",
    "hanjuku-hero": {"pip_mode": "show", "pip_rect": "256x144@(992,560)"},  # family: original-only
    "hanjuku-speedrun": "show",
}

# PiP スロットが対応できる幾何: 右レール（x=960..1280）内に余白を残して
# 収まる矩形だけを受理する。共通オーバーレイはレールの最上段または最下段に
# 全幅の帯を空ける方式なので、途中の縦位置やレール外・はみ出しは要素を
# かき消し得るため受け付けない（fail-closed で hidden へ縮退）。既定は
# 256x144 を右レール中央・下寄せ（左右 32px・上下 16px の余白）に置く。
PIP_RECT_PATTERN = re.compile(
    r"^\s*(\d+)\s*x\s*(\d+)\s*@\s*\(?\s*(-?\d+)\s*,\s*(-?\d+)\s*\)?\s*$")
PIP_SLOT_X = 960
PIP_SLOT_MAX_W = 320
PIP_SLOT_MIN_W = 160
PIP_SLOT_MIN_H = 100
PIP_SLOT_MAX_H = 400
PIP_SCREEN_H = 720
PIP_SCREEN_W = 1280
# 端からこの距離以内の縦位置だけを上段/下段の帯として扱う（余白付きを許容）。
PIP_SLOT_BAND_MARGIN = 64
# 既定は owner 指示（2026-12-20）: 256x144、右レール内に余白を残して右下。
DEFAULT_PIP_RECT = "256x144@(992,560)"

# PiP サイズの名前付きオプション（owner 指示 2026-12-20）。既存の pip_rect
# 汎用機構を活かし、設定の pip_rect にプリセット名を書けるようにする。
# - default: 現行既定 256x144@(992,560)（右レール内に左右32px・下16px余白）
# - small:   右レール右端寄せ 192x108@(1072,596)。右端・下端の余白は16px。
#            16:9 でスロット下限（w>=160, h>=100）を満たす最小寸法
#            （160x90 は h<100 で非対応）。
# - 320p:    320x180@(960,540)。#1095 前の既定（右レール幅いっぱいの16:9）。
#            「320p」は高さ320px（568x320）ではなく幅320px の版と解釈する。
#            高さ320px の16:9 は右レール幅320pxを超え、スロット検証で拒否される。
PIP_SIZE_PRESETS = {
    "default": DEFAULT_PIP_RECT,
    "small": "192x108@(1072,596)",
    "320p": "320x180@(960,540)",
}

# yield 対象になりうるのは sorengame が配信面を明け渡すコーナーだけであり、
# sorengame 自身・soren91 は対象外。allowlist への明記が前提で、ここでは
# 防御的に sorengame 自身も拒否する（自分自身への yield は意味を持たない）。
NEVER_YIELDED_FOR = frozenset({"sorengame"}) | HARD_EXCLUDED_CORNERS


def parse_pip_rect(text) -> tuple[int, int, int, int] | None:
    """``WxH@(X,Y)`` 形式を (w, h, x, y) に展開する。形式不正は None。"""
    if not isinstance(text, str):
        return None
    match = PIP_RECT_PATTERN.match(text)
    if not match:
        return None
    w, h, x, y = (int(match.group(i)) for i in range(1, 5))
    if w < 16 or h < 16 or x < 0 or y < 0:
        return None
    return (w, h, x, y)


def pip_rect_slot_compatible(rect: tuple[int, int, int, int]) -> bool:
    """右レール PiP スロットが要素をかき消さずに確保できる幾何かどうか。

    スロット実装は「レールの帯を空けて要素を詰める」方式で、右レール内
    （x=960..1280）の最上段または最下段の帯だけに対応する。レール外や
    画面外へはみ出す矩形はレール要素・ゲーム矩形・他コーナーへ重なり得る
    ため受理しない。中途半端な縦位置も帯を構成できないため拒否する。
    """
    w, h, x, y = rect
    if not (PIP_SLOT_MIN_W <= w <= PIP_SLOT_MAX_W):
        return False
    if not PIP_SLOT_MIN_H <= h <= PIP_SLOT_MAX_H:
        return False
    if x < PIP_SLOT_X or x + w > PIP_SCREEN_W:
        return False
    if y < 0 or y + h > PIP_SCREEN_H:
        return False
    top_band = y <= PIP_SLOT_BAND_MARGIN
    bottom_band = y + h >= PIP_SCREEN_H - PIP_SLOT_BAND_MARGIN
    return top_band or bottom_band


def normalize_pip_rect(text) -> str | None:
    """受理できる pip_rect を正規形 ``WxH@(X,Y)`` で返す。受理不能は None。

    ``default`` / ``small`` / ``320p`` のプリセット名も受理し、実矩形へ解決して
    からスロット整合を検証する。未知の名前・非対応矩形は None（fail-closed）。
    """
    if isinstance(text, str):
        preset = PIP_SIZE_PRESETS.get(text.strip().lower())
        if preset is not None:
            text = preset
    rect = parse_pip_rect(text)
    if rect is None or not pip_rect_slot_compatible(rect):
        return None
    w, h, x, y = rect
    return f"{w}x{h}@({x},{y})"


def parse_allowlist_entry(value) -> tuple[str, str | None]:
    """allowlist 1 エントリを (pip_mode, pip_rect|None) に正規化する。

    エントリは文字列（pip_mode のみ。pip_rect は既定）か、
    ``{"pip_mode": ..., "pip_rect": ...}`` のオブジェクトを取る。
    不明な pip_mode は hidden に倒し、pip_rect は正規形のみ残す。
    """
    pip_mode = DEFAULT_PIP_MODE
    pip_rect = None
    if isinstance(value, str):
        pip_mode = value if value in PIP_MODES else DEFAULT_PIP_MODE
    elif isinstance(value, dict):
        raw_mode = value.get("pip_mode")
        pip_mode = raw_mode if raw_mode in PIP_MODES else DEFAULT_PIP_MODE
        pip_rect = normalize_pip_rect(value.get("pip_rect"))
    return pip_mode, pip_rect


@dataclass(frozen=True)
class YieldDecision:
    """1コーナー開始時の yield 可否決定。"""

    mode: str  # "yield" | "legacy"
    corner: str
    pip_mode: str = DEFAULT_PIP_MODE
    # pip_mode=show のときの PiP 配置矩形（正規形 ``WxH@(X,Y)``）。
    # hidden / legacy では None。実行レイヤーは show かつ非 None のときだけ
    # soviet_now 側制御へ引き渡す。
    pip_rect: str | None = None
    reason: str = ""
    # 実行レイヤーが必ず守るべき不変条件の目印（ADR 0009 §4）。
    # yield 中に sorengame が再起動してもフォアグラウンドの配信面・
    # X11 フォーカスを奪ってはならない。
    must_not_steal_focus: bool = True
    # drain（試合終了待ち）を行わないことの明示。yield 決定時は常に True で、
    # 実行レイヤーは待機なしに即座に配信面を明け渡す。
    skip_drain: bool = False

    @property
    def yields(self) -> bool:
        return self.mode == "yield"


@dataclass(frozen=True)
class YieldConfig:
    """yield モードの設定。enabled が False（既定）なら全決定は legacy。"""

    enabled: bool = False
    # corner name -> pip_mode 文字列、または
    # {"pip_mode": ..., "pip_rect": ...} のオブジェクト。
    # pip_mode 未指定は hidden、pip_rect 未指定は既定矩形。
    allowlist: Mapping[str, object] = field(default_factory=dict)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "YieldConfig":
        """環境変数から設定を読む。壊れた JSON は fail-closed で無効扱い。

        - ``SOREN_YIELD_MODE_ENABLED``: "1" で有効（既定無効）
        - ``SOREN_YIELD_CORNER_ALLOWLIST``: JSON object
          ``{"weather": "hidden", "hanjuku-hero": {"pip_mode": "show",
          "pip_rect": "320x180@(960,0)"}}`` または配列
          ``["weather", "jiji-news"]``（pip_mode は hidden 既定）。
          未指定コーナーには ``DEFAULT_CORNER_ALLOWLIST`` の既定
          （共通オーバーレイ可視系コーナーの show）が効き、env の各
          エントリはコーナー単位で既定を上書きする。壊れた JSON は
          既定にも倒さず全体を無効化する（fail-closed）。
        """
        env = os.environ if env is None else env
        enabled = str(env.get("SOREN_YIELD_MODE_ENABLED", "") or "").strip() == "1"
        raw = str(env.get("SOREN_YIELD_CORNER_ALLOWLIST", "") or "").strip()
        allowlist: dict[str, object] = {
            key: (dict(value) if isinstance(value, dict) else value)
            for key, value in DEFAULT_CORNER_ALLOWLIST.items()
        }
        if raw:
            try:
                parsed = json.loads(raw)
            except Exception:
                # 壊れた設定で yield が発動してはいけない: 全体を無効化する
                return cls(enabled=False, allowlist={})
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, str) and item:
                        allowlist[item] = DEFAULT_PIP_MODE
            elif isinstance(parsed, dict):
                for key, value in parsed.items():
                    if not isinstance(key, str) or not key:
                        continue
                    if isinstance(value, str):
                        allowlist[key] = (value if value in PIP_MODES
                                          else DEFAULT_PIP_MODE)
                    elif isinstance(value, dict):
                        allowlist[key] = dict(value)
            else:
                return cls(enabled=False, allowlist={})
        return cls(enabled=enabled, allowlist=allowlist)


def validate_allowlist(allowlist: Mapping[str, object]) -> list[str]:
    """allowlist の問題点を列挙する（診断用。拒否は決定時に強制される）。"""
    problems: list[str] = []
    for corner in allowlist:
        if corner in HARD_EXCLUDED_CORNERS:
            problems.append(f"{corner}: ADR 0009 で明示除外されており yield 対象にできない")
        if corner in NEVER_YIELDED_FOR and corner not in HARD_EXCLUDED_CORNERS:
            problems.append(f"{corner}: 自分自身への yield は意味を持たない")
        pip_mode, pip_rect = parse_allowlist_entry(allowlist[corner])
        raw = allowlist[corner]
        raw_mode = raw if isinstance(raw, str) else (
            raw.get("pip_mode") if isinstance(raw, dict) else None)
        if raw_mode not in PIP_MODES:
            problems.append(f"{corner}: 不明な pip_mode {raw_mode!r}（hidden に倒す）")
        if isinstance(raw, dict) and raw.get("pip_rect") is not None and pip_rect is None:
            problems.append(
                f"{corner}: pip_rect {raw.get('pip_rect')!r} はスロット非対応"
                "（プリセット default/small/320p または右レール内"
                " x=960..1280/w=160..320/h=100..400、上下端の帯のみ。hidden に倒す）")
    return problems


def decide_corner_yield(corner: str, config: YieldConfig | None = None,
                        *, adapter: str | None = None) -> YieldDecision:
    """コーナー開始時の yield 可否を決定する。すべての不明瞭さは legacy に倒す。

    ``adapter`` は catalog から引いたコーナーの adapter。pip_mode=show の
    成立判定に使う（共通オーバーレイ可視系かどうか）。adapter 不明のまま
    show は成立させない。
    """
    config = config or YieldConfig()
    corner = str(corner or "")

    def legacy(reason: str) -> YieldDecision:
        return YieldDecision(mode="legacy", corner=corner, reason=reason, skip_drain=False)

    if not config.enabled:
        return legacy("yield mode disabled (既定 OFF)")
    if not corner:
        return legacy("corner 不明")
    if corner in HARD_EXCLUDED_CORNERS:
        return legacy(f"{corner} は ADR 0009 で明示除外（強制拒否）")
    if corner in NEVER_YIELDED_FOR:
        return legacy(f"{corner} 自身への yield は無効")
    if corner not in config.allowlist:
        return legacy("allowlist 外（fail-closed）")
    pip_mode, pip_rect = parse_allowlist_entry(config.allowlist.get(corner))
    reason = "allowlisted"
    if pip_mode != "show":
        # hidden では矩形を載せない: 実行レイヤーが誤って表示側に倒れる
        # 経路を決定の時点で断つ。
        pip_rect = None
    if pip_mode == "show":
        # (b) フルスクリーン系 / adapter 不明では show は成立させない。
        # yield（裏進行）自体は行い、表示だけ hidden に縮退する。
        if adapter not in OVERLAY_VISIBLE_ADAPTERS:
            pip_mode = DEFAULT_PIP_MODE
            pip_rect = None
            reason = ("allowlisted; pip_mode=show は共通オーバーレイ可視系"
                      f"（adapter={adapter!r} では不可）ではないため hidden に縮退")
        else:
            # pip_rect 未指定は既定矩形。指定がスロット非対応なら hidden へ縮退
            # （ずれた矩形はレール要素をかき消すため、表示しない側に倒す）。
            if pip_rect is None:
                raw = config.allowlist.get(corner)
                if isinstance(raw, dict) and raw.get("pip_rect") is not None:
                    pip_mode = DEFAULT_PIP_MODE
                    reason = ("allowlisted; pip_rect がスロット非対応のため"
                              " hidden に縮退")
                else:
                    pip_rect = normalize_pip_rect(DEFAULT_PIP_RECT)
    return YieldDecision(
        mode="yield",
        corner=corner,
        pip_mode=pip_mode,
        pip_rect=pip_rect,
        reason=reason,
        skip_drain=True,
    )
