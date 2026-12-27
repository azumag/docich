"""Comment-reply support for the participatory TRPG / mystery corner.

Three jobs, all read-only and fail-open:

* ``build``: the prompt profile while ``trpg-view`` owns the main screen.
* ``recent_memo``: a short memo for the minutes after the corner ends. Replies
  to its viewers are often generated after the Soviet game is back on screen,
  when the profile no longer applies.
* ``drop_ballots``: remove game input (``!2``, a suspect's name) from the reply
  batch, so a ballot is counted by the corner and not answered as small talk.

Facts come only from ``trpg_session.public``: it withholds the culprit until the
answer is revealed on screen, and never exposes viewer ids.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from .. import trpg_corner as core, trpg_session
from ..naming import runtime_directory
from ..trpg_view import VIEW_NAME as TRPG_VIEW

STATE_FILE = "trpg_corner_state.json"
STATE_LIMIT = 256 * 1024
RECENT_SECONDS = 600
MEMO_LIMIT = 900
STATE_TEXT_LIMIT = 1200

GAME_RULES_EN = (
    "【Current Game Rules (Participatory TRPG / mystery)】\n"
    "Viewers steer a short mystery. In each scene they vote for the next action, through a "
    "Twitch poll or by sending the choice number in chat. After the scenes, viewers accuse a "
    "suspect by sending the suspect's number or name in chat, and then the answer is revealed.\n"
    "A bare number or !number is a ballot, never a quantity, an order or a card. Never reveal or "
    "hint at the culprit before the answer is revealed. Never explain this corner with the Soviet "
    "game's rules (countries, merging, score)."
)
GAME_RULES_JA = (
    "\t【現在のゲームの基本ルール（参加型TRPG・推理コーナー）】\n"
    "\t- 短い推理劇を視聴者の投票で進める。各シーンの行動は、Twitchのアンケートか、コメントで番号を送って選ぶ\n"
    "\t- 最後の推理タイムは、犯人だと思う容疑者の番号か名前をコメントで送る。そのあと答え合わせ\n"
    "\t- 数字だけや「!数字」のコメントは投票であり、枚数・注文・カードの話ではない\n"
    "\t- 答え合わせの前に犯人を明かしたり、ほのめかしたりしないこと\n"
    "\t- ソ連ゲームの国・併合・得点のルールで説明しないこと"
)
OPS_LINES = (
    "- このコーナーの投票と推理は受付時間が決まっている。時間が来るとアンケートは画面から消える",
)
_NUMBER_NOTE = "番号だけのコメント（!2 や 2）は投票で、枚数や注文の意味ではない。"
_PHASES = {
    "IDLE": "開始準備中", "SCENE": "シーン紹介中（このあと投票を受け付ける）", "CHOICE": "行動の投票を受付中",
    "RESOLVE": "投票の集計中", "CLIMAX": "推理タイムで、犯人の予想を受付中",
    "REVEAL": "答え合わせ中", "END": "終了", "FAILED": "中断", "TIMEOUT": "時間切れで終了",
}


def _clean(text, limit: int) -> str:
    text = "".join(" " if ch.isspace() else ch for ch in str(text)
                   if ch.isspace() or (ch >= " " and ch not in "$`\\<>\x7f"))
    return " ".join(text.split())[:limit]


def _numbered(items) -> str:
    return "、".join(f"{i}番={_clean(item, 60)}" for i, item in enumerate(items, 1))


def _read_json(path: Path):
    try:
        if path.stat().st_size > STATE_LIMIT:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _load(state_dir) -> tuple[dict | None, dict | None]:
    """The corner's lifecycle state and its bound session (either may be None)."""
    if state_dir is None:
        return None, None
    corner = _read_json(Path(state_dir) / STATE_FILE)
    identity = corner.get("trpg_program_runtime_identity") if corner else None
    if not isinstance(identity, dict) or identity.get("game") != TRPG_VIEW:
        return corner, None
    try:
        path = runtime_directory(Path(state_dir), identity["runtime_id"]) / trpg_session.SESSION_FILE
        return corner, trpg_session.load(path, identity, related=True)
    except (OSError, ValueError, KeyError, TypeError):
        return corner, None


def _public(session, now):
    try:
        return trpg_session.public(session, now=now) if session else None
    except (KeyError, TypeError, ValueError, StopIteration):
        return None


def _facts(view) -> list[str]:
    phase = view["phase"]
    facts = [f"題名は「{_clean(view['title'], 60)}」。いまは{_PHASES.get(phase, '進行中')}。"]
    if view["scene_text"]:
        facts.append(f"場面: {_clean(view['scene_text'], 260)}")
    # Not during SCENE: the ballot is still closed, so a listed number would
    # invite votes that nobody counts.
    if phase in {"CHOICE", "RESOLVE"}:
        facts.append(f"選択肢は{_numbered(view['choices'])}。")
    if phase in {"CLIMAX", "REVEAL"}:
        facts.append(f"容疑者は{_numbered(view['suspects'])}。")
    if phase == "CHOICE":
        facts.append(("Twitchのアンケートか、" if view["poll_active"] else "") + "コメントの番号で投票できる。")
    elif phase == "CLIMAX":
        facts.append("推理はアンケートではなく、コメントで番号か名前を送る。")
    elif phase != "REVEAL":
        facts.append("いまは投票の受付時間外。")
    if view.get("answer"):
        facts.append(f"正解は{_clean(view['answer'], 60)}。決め手は{_clean(view.get('trick', ''), 200)}。"
                     f"的中は{view.get('correct_count', 0)}人。")
    elif phase == "CLIMAX":
        facts.append("正解はまだ発表していない。")
    return facts


def build(state_dir, *, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    _, session = _load(state_dir)
    view = _public(session, now)
    facts = "".join(_facts(view)) if view else "進行状況は未取得。"
    head = "現在のメイン画面: 参加型TRPG・推理コーナー。"
    return {
        "schema": 1,
        "game": TRPG_VIEW,
        "game_state": (head + _NUMBER_NOTE + "ソ連ゲームのスコア・盤面・建国統計はこのコーナーの状況ではない。"
                       + facts)[:STATE_TEXT_LIMIT],
        "ui_memo": ("【いまの画面】" + head + _NUMBER_NOTE + facts)[:MEMO_LIMIT],
        "game_rules": GAME_RULES_EN,
        "game_rules_ja": GAME_RULES_JA,
        "ops_lines": list(OPS_LINES),
    }


def _active_game(state_dir) -> str:
    canonical = _read_json(Path(state_dir) / "game_switch.json") or {}
    active = canonical.get("active")
    game = active.get("game") if isinstance(active, dict) else ""
    return game if isinstance(game, str) else ""


def recent_memo(state_dir, *, now: float | None = None) -> str:
    """Memo while the corner's viewers may still be talking about it."""
    now = time.time() if now is None else now
    if state_dir is None or _active_game(state_dir) == TRPG_VIEW:
        return ""
    corner, session = _load(state_dir)
    ended = corner.get("completed_at") if corner else None
    if type(ended) not in (int, float) or not 0 <= now - ended <= RECENT_SECONDS:
        return ""
    view = _public(session, now)
    if not view or view["phase"] == "IDLE":
        return ""
    text = (f"【少し前に終わったコーナー】約{max(1, round((now - ended) / 60))}分前まで、参加型TRPG・推理コーナー"
            f"「{_clean(view['title'], 60)}」を放送していた。行動はTwitchのアンケートかコメントの番号で投票し、"
            "最後の推理はコメントで容疑者の番号か名前を送る仕組みだった。" + _NUMBER_NOTE
            + "アンケートは受付時間が終わると画面から消える。いまは受付終了。"
            + f"容疑者は{_numbered(view['suspects'])}。")
    if view.get("answer"):
        text += f"正解は{_clean(view['answer'], 60)}。"
    return (text + "投票・アンケート・推理・入力方法の話が来たら、このコーナーの話として答えること。"
            "このコーナーと関係のないコメントでは持ち出さない。")[:MEMO_LIMIT]


def _atomic_write_text(path: Path, payload: str) -> None:
    """Replace one text file without exposing a truncated destination."""
    path = Path(path)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def drop_ballots(state_dir, batch: Path, metadata: Path, *, now: float | None = None) -> int:
    """Remove ballots from a reply batch and its aligned metadata, in place.

    A row is a ballot when the corner already counted its message id, or when
    the matching window is open right now (the corner polls once a second, so
    the comment worker can be first). Late or mistyped input stays: it is
    answered using the profile or the recent memo.
    """
    now = time.time() if now is None else now
    corner, session = _load(state_dir)
    if not session:
        return 0
    counted = session.get("ballot_ids")
    counted = set(counted) if isinstance(counted, list) else set()
    live = _active_game(state_dir) == TRPG_VIEW
    lines = batch.read_text(encoding="utf-8").splitlines()
    metadata_text = metadata.read_text(encoding="utf-8")
    rows = metadata_text.splitlines()
    if len(rows) != len(lines):
        return 0
    kept_lines, kept_rows = [], []
    for line, raw in zip(lines, rows):
        row = json.loads(raw)
        body = line
        for tag in ("[BITS] ", "[EMOTE] "):
            body = body.removeprefix(tag)
        body = body.partition(": ")[2]
        ident = row.get("message_id")
        if (ident and ident in counted) or (live and core.is_ballot(session["state"], body)):
            continue
        row["line_index"] = len(kept_lines)
        kept_lines.append(line)
        kept_rows.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
    dropped = len(lines) - len(kept_lines)
    if dropped:
        metadata_payload = "".join(row + "\n" for row in kept_rows)
        batch_payload = "".join(line + "\n" for line in kept_lines)
        original_metadata = metadata_text
        # 2ファイルを同時に rename する primitive はない。個々の置換を atomic
        # にし、batch 側の置換失敗時は metadata を元へ戻して、通常の OS エラーで
        # 行配列だけがずれた状態を残さない。プロセス強制終了がちょうど置換の
        # 間に入る狭い窓は残るが、少なくとも中途半端に truncate されたファイルは
        # 読み手へ見えない。
        _atomic_write_text(metadata, metadata_payload)
        try:
            _atomic_write_text(batch, batch_payload)
        except OSError:
            try:
                _atomic_write_text(metadata, original_metadata)
            except OSError:
                pass
            raise
    return dropped


def main(argv: list[str] | None = None) -> int:
    from .game_profile import default_state_dir

    parser = argparse.ArgumentParser(prog="docich-comment-trpg")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("recent-memo")
    drop = commands.add_parser("drop-ballots")
    drop.add_argument("--batch", type=Path, required=True)
    drop.add_argument("--metadata", type=Path, required=True)
    args = parser.parse_args(argv)
    state_dir = default_state_dir()
    try:
        if args.command == "recent-memo":
            sys.stdout.write(recent_memo(state_dir))
        else:
            print(drop_ballots(state_dir, args.batch, args.metadata))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
