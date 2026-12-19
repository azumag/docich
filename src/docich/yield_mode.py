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
  定められた対象であり、設定ミスで yield 化されてはいけない。
- yield 中に sorengame が再起動しても配信面・X11 フォーカスを奪わない
  契約は、実行レイヤーが引き継ぐ不変条件として decision に carry する
  （``must_not_steal_focus`` は常に True。呼び出し側が反しないための目印）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping

# ADR 0009: soren91 は yield 対象から明示除外。allowlist に書かれても拒否する。
HARD_EXCLUDED_CORNERS = frozenset({"soren91"})

PIP_MODES = frozenset({"hidden", "show"})
DEFAULT_PIP_MODE = "hidden"

# yield 対象になりうるのは sorengame が配信面を明け渡すコーナーだけであり、
# sorengame 自身・soren91 は対象外。allowlist への明記が前提で、ここでは
# 防御的に sorengame 自身も拒否する（自分自身への yield は意味を持たない）。
NEVER_YIELDED_FOR = frozenset({"sorengame"}) | HARD_EXCLUDED_CORNERS


@dataclass(frozen=True)
class YieldDecision:
    """1コーナー開始時の yield 可否決定。"""

    mode: str  # "yield" | "legacy"
    corner: str
    pip_mode: str = DEFAULT_PIP_MODE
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
    # corner name -> pip_mode ("hidden" | "show")。pip_mode 未指定は hidden。
    allowlist: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "YieldConfig":
        """環境変数から設定を読む。壊れた JSON は fail-closed で無効扱い。

        - ``SOREN_YIELD_MODE_ENABLED``: "1" で有効（既定無効）
        - ``SOREN_YIELD_CORNER_ALLOWLIST``: JSON object
          ``{"weather": "hidden", "jiji-news": "show"}`` または配列
          ``["weather", "jiji-news"]``（pip_mode は hidden 既定）
        """
        env = os.environ if env is None else env
        enabled = str(env.get("SOREN_YIELD_MODE_ENABLED", "") or "").strip() == "1"
        raw = str(env.get("SOREN_YIELD_CORNER_ALLOWLIST", "") or "").strip()
        allowlist: dict[str, str] = {}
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
                    allowlist[key] = value if value in PIP_MODES else DEFAULT_PIP_MODE
            else:
                return cls(enabled=False, allowlist={})
        return cls(enabled=enabled, allowlist=allowlist)


def validate_allowlist(allowlist: Mapping[str, str]) -> list[str]:
    """allowlist の問題点を列挙する（診断用。拒否は決定時に強制される）。"""
    problems: list[str] = []
    for corner in allowlist:
        if corner in HARD_EXCLUDED_CORNERS:
            problems.append(f"{corner}: ADR 0009 で明示除外されており yield 対象にできない")
        if corner in NEVER_YIELDED_FOR and corner not in HARD_EXCLUDED_CORNERS:
            problems.append(f"{corner}: 自分自身への yield は意味を持たない")
        if allowlist[corner] not in PIP_MODES:
            problems.append(f"{corner}: 不明な pip_mode {allowlist[corner]!r}（hidden に倒す）")
    return problems


def decide_corner_yield(corner: str, config: YieldConfig | None = None) -> YieldDecision:
    """コーナー開始時の yield 可否を決定する。すべての不明瞭さは legacy に倒す。"""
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
    pip_mode = config.allowlist.get(corner)
    if pip_mode not in PIP_MODES:
        pip_mode = DEFAULT_PIP_MODE
    return YieldDecision(
        mode="yield",
        corner=corner,
        pip_mode=pip_mode,
        reason="allowlisted",
        skip_drain=True,
    )
