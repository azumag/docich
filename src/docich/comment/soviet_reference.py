"""Compact Soviet reference statistics for non-Soviet comment screens.

The full Soviet game-state memo intentionally mixes final-score history with
live board assistance.  That mixture is correct only while the Soviet game owns
the main screen.  This module builds the deliberately smaller block used when a
different corner owns the screen: it keeps aggregate final-score and founding
history available for Soviet questions, while making the separation from the
current screen explicit and omitting every live-board/next-move detail.
"""

from __future__ import annotations

import argparse
from pathlib import Path

# The reference block is prompt context, not a replay of the history files.  It
# therefore carries aggregate values plus at most one latest founding row per
# label.  Values read from runtime files are bounded before interpolation so a
# corrupt local file cannot expand the prompt without bound.
MAX_OUTPUT_CHARS = 600
MAX_LOCAL_TS_CHARS = 32
MAX_NUMBER_CHARS = 13
_BAD_CHARS = set("$`\\<>\x7f")


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = "".join(
        ch for ch in value.strip()
        if ch >= " " and ch not in _BAD_CHARS
    )
    return cleaned[:limit]


def _bounded_int(value: object) -> int | None:
    try:
        number = int(value)  # type: ignore[arg-type]
    except Exception:
        return None
    # Normal Soviet scores and game numbers are far below this limit.  A very
    # long digit string is evidence of a corrupt row, not a useful statistic.
    if len(str(number)) > MAX_NUMBER_CHARS:
        return None
    return number


def _fmt_int(value: int | None) -> str:
    if value is None:
        return "不明"
    text = str(value)
    return text if len(text) <= MAX_NUMBER_CHARS else "不明"


def _score_stats(path: Path) -> dict[str, int | None]:
    count = 0
    total = 0
    highest: int | None = None
    latest: int | None = None
    try:
        with path.open(encoding="utf-8", errors="ignore") as stream:
            for raw in stream:
                cols = raw.rstrip("\r\n").split("\t")
                if not cols:
                    continue
                score = _bounded_int(cols[-1])
                if score is None:
                    continue
                count += 1
                total += score
                latest = score
                highest = score if highest is None else max(highest, score)
    except Exception:
        pass
    return {"count": count, "total": total, "highest": highest, "latest": latest}


def _creation_stats(path: Path) -> dict[str, object]:
    count = 0
    latest: dict[str, object] | None = None
    available = False
    try:
        with path.open(encoding="utf-8", errors="ignore") as stream:
            available = True
            for raw in stream:
                cols = raw.rstrip("\r\n").split("\t")
                if len(cols) < 5:
                    continue
                count += 1
                latest = {
                    "local_ts": _clean_text(cols[1], MAX_LOCAL_TS_CHARS) or "不明",
                    "game_num": _bounded_int(cols[2]),
                    "score": _bounded_int(cols[3]),
                    "turns": _bounded_int(cols[4]),
                }
    except Exception:
        pass
    return {"count": count, "latest": latest, "available": available}


def _rounded_average(total: int, count: int) -> int:
    # Integer arithmetic keeps even a corrupt very large history total inside
    # the same bounded formatting path instead of depending on float conversion.
    if total < 0:
        return -((-total + count // 2) // count)
    return (total + count // 2) // count


def _score_line(stats: dict[str, int | None]) -> str:
    count = int(stats["count"] or 0)
    if count <= 0:
        return "終了スコア: 履歴は未取得"
    average = _rounded_average(int(stats["total"] or 0), count)
    return (
        f"終了スコア: 件数={_fmt_int(count)}, 全体平均={_fmt_int(average)}, "
        f"全体最高={_fmt_int(stats['highest'])}, 直近終了スコア={_fmt_int(stats['latest'])}"
    )


def _creation_part(label: str, stats: dict[str, object]) -> str:
    count = int(stats.get("count") or 0)
    latest = stats.get("latest") if isinstance(stats.get("latest"), dict) else None
    if not stats.get("available"):
        return f"{label}: 履歴は未取得"
    if count <= 0 or latest is None:
        return f"{label} total=0, 直近なし"
    parts = [f"{label} total={_fmt_int(count)}", f"直近={latest.get('local_ts') or '不明'}"]
    game_num = latest.get("game_num") if isinstance(latest.get("game_num"), int) else None
    score = latest.get("score") if isinstance(latest.get("score"), int) else None
    turns = latest.get("turns") if isinstance(latest.get("turns"), int) else None
    if game_num is not None:
        parts.append(f"Game#{game_num}")
    if score is not None:
        parts.append(f"score={score}")
    if turns is not None:
        parts.append(f"turns={turns}")
    return ", ".join(parts)


def build_reference(score_history: Path, russia_history: Path, soviet_history: Path) -> str:
    """Build the fixed compact reference block.

    Missing or unreadable files are represented as zero/unknown statistics
    rather than suppressing the whole block: the labels and usage rule are the
    guard against treating this reference as the current screen.
    """
    score = _score_line(_score_stats(score_history))
    russia = _creation_part("ロシア建国", _creation_stats(russia_history))
    soviet = _creation_part("ソ連建国", _creation_stats(soviet_history))
    text = "\n".join((
        "参考統計（現在の画面ではないソ連ゲーム。コメントがソ連ゲームの話題のときだけ使う）:",
        score,
        f"建国履歴（各直近1件まで）: {russia}; {soviet}",
        "利用ルール: 現在の盤面・次手・現在のスコアはここに含めない。現在画面の説明には使わない。",
    ))
    # All interpolated values are already bounded, so this is only a final
    # fail-closed cap for future edits.  Never let a malformed runtime file
    # decide the prompt size.
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS - 1].rstrip(" ,;") + "…"
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="build compact Soviet reference statistics")
    parser.add_argument("score_history", type=Path)
    parser.add_argument("russia_history", type=Path)
    parser.add_argument("soviet_history", type=Path)
    args = parser.parse_args(argv)
    print(build_reference(args.score_history, args.russia_history, args.soviet_history))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
