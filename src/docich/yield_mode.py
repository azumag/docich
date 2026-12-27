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
- soren91 コーナー（id ``meriken``、adapter=meriken, game=soren91）は
  2026-12-27 の owner 指示で yield 対象へ変更された。soren91 表示中も
  ソ連ゲームをバックグラウンドで継続し、PiP（既定 256x144）で並行表示する。
  ADR 0009 の明示除外はこの owner 指示で解除された。
- yield 中に sorengame が再起動しても配信面・X11 フォーカスを奪わない
  契約は、実行レイヤーが引き継ぐ不変条件として decision に carry する
  （``must_not_steal_focus`` は常に True。呼び出し側が反しないための目印）。

pip_mode の 2 系統契約（ADR 0009 §5.4 / 段階 3）:

- 共通オーバーレイ可視系のコーナー（adapter が game/text_game/nethack/
  meriken/soren91 のゲーム矩形系）でのみ ``pip_mode = show`` + ``pip_rect``
  が許可される。
- 1280x720 フルスクリーン系（weather 等の view コーナー）は
  共通オーバーレイが全面で覆われるため PiP の配置先が存在せず、
  ``show`` を設定しても hidden へ縮退する（fail-closed。yield 自体は行う）。
  例外は ``FULLSCREEN_PIP_ADAPTERS`` — view 側に PiP 予約枠を持つ
  adapter（jiji_news/mystery の右上端 256x144@(992,16)）で、予約枠に
  一致する明示 ``pip_rect`` のみ受理する。
- adapter が不明（catalog から引けない）なら show は成立させない。
  「分からないものは表示しない」が配置事故の最も安全な側だからである。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping

from .broadcast_pip_catalog import (
    PIP_RECT_PATTERN,
    parse_pip_rect,
    pip_rect_slot_kind,
    preset_rect,
    preset_rects,
)

# ADR 0009: soren91 は元々 yield 対象から明示除外されていたが、
# 2026-12-27 の owner 指示「soren91 のとき PiP 144 モードでソ連ゲームを
# 並行稼働する」で除外は解除された。allowlist に書かれても拒否したい
# コーナーが今後出たらここへ追加する。
HARD_EXCLUDED_CORNERS = frozenset()

PIP_MODES = frozenset({"hidden", "show"})
DEFAULT_PIP_MODE = "hidden"

# 共通オーバーレイ可視系（960x540 ゲーム矩形＋共有レール）の adapter。
# これ以外（view 系フルスクリーンコーナー）は共通オーバーレイが全面で
# 覆われるため、共通オーバーレイの PiP スロットは配信に出ない。meriken/soren91 は
# soren91 コーナーの adapter で、標準ゲーム矩形（0,90,960,540）と共有レールを
# 使うため PiP スロットが有効。paper は game="paper-view"
# の view 描画で矩形系ではないため含めない（live_eligible=false でもある）。
OVERLAY_VISIBLE_ADAPTERS = frozenset({"game", "text_game", "nethack", "meriken", "soren91"})

# (b) フルスクリーン view 系でも、コーナー側レイアウトに PiP 予約枠
# （セーフエリア）を持つ adapter（ADR 0009 §5.4 の「表示したいコーナーだけ
# 予約枠を設けたうえで pip_rect を許可」に対応）。jiji_news は 2026-12-27
# owner 指示で view の右上端 256x144@(992,16) に PiP を置くため、
# jiji_news_view の右上に予約枠を確保してある。mystery も同日の owner
# 指示で右上端に同じ PiP を置くため mystery_view の右上に予約枠を確保。
# この系では予約枠に一致する明示 pip_rect のみを受理し、既定矩形への
# フォールバックは行わない（予約していない領域を隠さないため）。
FULLSCREEN_PIP_ADAPTERS = frozenset({"jiji_news", "mystery"})

# 共通オーバーレイ可視系コーナーの既定 allowlist（owner 指示 2026-12-20:
# PiP 対象を矩形系コーナーへ拡大）。env 未設定でもコード管理の既定として
# 効き、SOREN_YIELD_CORNER_ALLOWLIST の各エントリがコーナー単位で上書きする。
# フルスクリーン系（adapter が weather/yoso/doushi/puyo/trpg/
# lawsim/kenbun/newcorner/research_paper/ai_civ_observer/watch_streak/paper/
# tsuitate の view コーナー）は共通オーバーレイが全面で覆われて
# PiP の配置先が無いため、ここには入れない（allowlist 外 = legacy の
# fail-closed。show を env で指定しても adapter 判定で hidden に縮退する）。
# 例外は FULLSCREEN_PIP_ADAPTERS（view 側に予約枠を確保済みの adapter）で、
# jiji-news と mystery は 2026-12-27 owner 指示で右上端の top_right
# プリセットに PiP 144 を出す。
# soren91/meriken は 2026-12-27 owner 指示で ADR 0009 の明示除外を解除し、
# PiP 144（catalog default プリセット 256x144）でソ連ゲーム並行稼働の対象にした。
# 既存の hanjuku-hero 設定はカタログの default プリセットで明示的に維持する。
DEFAULT_CORNER_ALLOWLIST: Mapping[str, object] = {
    "text-game": "show",
    "toire-go": "show",
    "nethack": {"pip_mode": "show", "pip_rect": "live_status"},
    "hanjuku-hero": {"pip_mode": "show", "pip_rect": "default"},  # family: original-only
    "hanjuku-speedrun": "show",
    "meriken": {"pip_mode": "show", "pip_rect": "default"},
    # soren91_corner.json の fixed identity ("meriken", "soren91") の
    # ゲーム名側。pending corner が game 名で来る経路でも同じ挙動にするため
    # 併記する。
    "soren91": {"pip_mode": "show", "pip_rect": "default"},
    # フルスクリーン view 系だが右上端に PiP 予約枠を持つ（owner 指示
    # 2026-12-27）。jiji_news_view が右上 x>=744,y<=120（stage 座標）を
    # セーフエリアとして空けてある。
    "jiji-news": {"pip_mode": "show", "pip_rect": "top_right"},
    # フルスクリーン view 系だが右上端に PiP 予約枠を持つ（owner 指示
    # 2026-12-27）。mystery_view が右上 x>=744,y<=120（stage 座標）を
    # セーフエリアとして空けてある。
    "mystery": {"pip_mode": "show", "pip_rect": "top_right"},
}

# PiP スロットが対応できる幾何は overlays/broadcast_pip_presets.json を
# 正本とする。右レール（sidebar）ではレールの最上段または最下段の帯、
# bottom-rail では LIVE STATUS 帯の右端を使う。カタログに収まらない矩形は
# 要素をかき消し得るため受け付けない（fail-closed で hidden へ縮退）。
PIP_SIZE_PRESETS = preset_rects()
# 既定は owner 指示（2026-12-20）の catalog ``default`` プリセット。
DEFAULT_PIP_RECT = preset_rect("default") or ""


# yield 対象になりうるのは sorengame が配信面を明け渡すコーナーだけであり、
# sorengame 自身は対象外。allowlist への明記が前提で、ここでは
# 防御的に sorengame 自身も拒否する（自分自身への yield は意味を持たない）。
NEVER_YIELDED_FOR = frozenset({"sorengame"}) | HARD_EXCLUDED_CORNERS


def pip_rect_slot_compatible(rect: tuple[int, int, int, int]) -> bool:
    """PiP を要素をかき消さずに配置できるカタログ幾何かどうか。"""
    return pip_rect_slot_kind(rect) is not None


def normalize_pip_rect(text) -> str | None:
    """受理できる pip_rect を正規形 ``WxH@(X,Y)`` で返す。受理不能は None。

    カタログのプリセット名（``default`` / ``small`` / ``320p`` /
    ``live_status`` / ``top_right``）も受理し、実矩形へ解決してから
    スロット整合を検証する。
    未知の名前・非対応矩形は None（fail-closed）。
    """
    if isinstance(text, str):
        preset = preset_rect(text)
        if preset is not None:
            text = preset
    rect = parse_pip_rect(text)
    if rect is None or not pip_rect_slot_compatible(rect):
        return None
    w, h, x, y = rect
    return f"{w}x{h}@({x},{y})"


# FULLSCREEN_PIP_ADAPTERS ごとの予約枠正本矩形（正規形）。jiji_news と
# mystery は view 右上端の top_right プリセット相当だけをセーフエリア
# として確保してある。それ以外の矩形（default 等の右下系）は本文・
# 要点欄に重なるため受理しない（hidden へ縮退）。
FULLSCREEN_PIP_RESERVED_RECTS = {
    "jiji_news": frozenset(r for r in {normalize_pip_rect("top_right")} if r),
    "mystery": frozenset(r for r in {normalize_pip_rect("top_right")} if r),
}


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
                "（overlays/broadcast_pip_presets.json のプリセットまたは"
                "スロット制約を満たす矩形のみ。hidden に倒す）")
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
        overlay_visible = adapter in OVERLAY_VISIBLE_ADAPTERS
        fullscreen_pip = adapter in FULLSCREEN_PIP_ADAPTERS
        # (b) フルスクリーン系 / adapter 不明では show は成立させない。
        # 予約枠を持つ FULLSCREEN_PIP_ADAPTERS だけ例外とする。
        # yield（裏進行）自体は行い、表示だけ hidden に縮退する。
        if not overlay_visible and not fullscreen_pip:
            pip_mode = DEFAULT_PIP_MODE
            pip_rect = None
            reason = ("allowlisted; pip_mode=show は共通オーバーレイ可視系"
                      f"（adapter={adapter!r} では不可）ではないため hidden に縮退")
        elif fullscreen_pip and not overlay_visible and \
                pip_rect not in FULLSCREEN_PIP_RESERVED_RECTS.get(adapter, frozenset()):
            # フルスクリーン系は予約枠に一致する明示 pip_rect だけを受理する。
            # 未指定への既定矩形フォールバックも、予約枠外の明示矩形
            # （default の右下等）も拒否する（予約していない領域を隠す）。
            pip_mode = DEFAULT_PIP_MODE
            pip_rect = None
            reason = ("allowlisted; フルスクリーン系では予約枠に一致する"
                      "明示 pip_rect が必須のため hidden に縮退")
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
                    if pip_rect is None:
                        pip_mode = DEFAULT_PIP_MODE
                        reason = ("allowlisted; 既定 pip_rect がスロット非対応のため"
                                  " hidden に縮退")
    return YieldDecision(
        mode="yield",
        corner=corner,
        pip_mode=pip_mode,
        pip_rect=pip_rect,
        reason=reason,
        skip_drain=True,
    )
