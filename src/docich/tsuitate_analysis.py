"""Small, deterministic post-game explanations, not a strength/search engine.

Inputs are the complete annotated *public* replay accepted by read_kifu_detail.
We compare local board changes and the recorded reply. Alternatives deliberately
cover board moves only: movement, blocking, promotion and own-king safety are
checked, but drops, repetition and deeper variations are not searched. Nothing
here reconstructs what a player knew behind the screen or grades their intent.
"""
from __future__ import annotations

from . import shogi_board as sb

LIMIT = "公開後の盤面での比較で、当時の見え方や最善手は判定していません。"
UNAVAILABLE = "盤面を照合できないため、この区間の狙いや代案は判断できません。"
_VALUE = {"P": 1, "L": 3, "N": 3, "S": 5, "G": 6, "B": 8, "R": 10, "K": 0}


def _side(piece):
    return "sente" if piece[-1].isupper() else "gote"


def _square(index):
    return str(9 - index % 9) + sb.RANKS[index // 9]


def _index(square):
    return sb.RANKS.index(square[1]) * 9 + 9 - int(square[0])


def _square_ja(square):
    return f"{square[0]}{sb.RANK_KANJI[sb.RANKS.index(square[1])]}"


def _destination(usi):
    return _index(usi[2:4])


def attacks(board, source, target):
    """Piece geometry including blockers; not a checkmate/legal-move claim."""
    piece = board[source]
    if not piece or source == target:
        return False
    dr, dc = target // 9 - source // 9, target % 9 - source % 9
    forward = -1 if _side(piece) == "sente" else 1
    r = dr * forward
    role = piece.upper()
    if role in {"G", "+P", "+L", "+N", "+S"}:
        return (r, dc) in {(1, -1), (1, 0), (1, 1), (0, -1), (0, 1), (-1, 0)}
    if role == "P":
        return (r, dc) == (1, 0)
    if role == "N":
        return r == 2 and abs(dc) == 1
    if role == "S":
        return (r, dc) in {(1, -1), (1, 0), (1, 1), (-1, -1), (-1, 1)}
    if role == "K":
        return max(abs(dr), abs(dc)) == 1
    if role == "+B" and abs(dr) + abs(dc) == 1:
        return True
    if role == "+R" and abs(dr) == abs(dc) == 1:
        return True
    ray = ((role in {"B", "+B"} and abs(dr) == abs(dc))
           or (role in {"R", "+R"} and (dr == 0 or dc == 0))
           or (role == "L" and dc == 0 and r > 0))
    if not ray:
        return False
    step_r, step_c = (dr > 0) - (dr < 0), (dc > 0) - (dc < 0)
    row, col = source // 9 + step_r, source % 9 + step_c
    while (row, col) != (target // 9, target % 9):
        if board[row * 9 + col]:
            return False
        row, col = row + step_r, col + step_c
    return True


def _checked(board, side):
    kings = [i for i, p in enumerate(board) if p == ("K" if side == "sente" else "k")]
    # A malformed board must not authorize a candidate.
    if len(kings) != 1:
        return True
    return any(p and _side(p) != side and attacks(board, i, kings[0])
               for i, p in enumerate(board))


def board_candidates(board, side):
    """Locally checked on-board alternatives; excludes drops and king captures."""
    for source, piece in enumerate(board):
        if not piece or _side(piece) != side:
            continue
        for target, captured in enumerate(board):
            if captured and (_side(captured) == side or captured.upper() == "K"):
                continue
            if not attacks(board, source, target):
                continue
            origin, destination = _square(source), _square(target)
            zone = "abc" if side == "sente" else "ghi"
            promotion = (piece.upper() in sb.PROMOTED
                         and (origin[1] in zone or destination[1] in zone))
            last = "a" if side == "sente" else "i"
            last_two = "ab" if side == "sente" else "hi"
            forced = ((piece.upper() in {"P", "L"} and destination[1] == last)
                      or (piece.upper() == "N" and destination[1] in last_two))
            for promote in ((False, True) if promotion else (False,)):
                if forced and not promote:
                    continue
                after = list(board)
                after[source] = None
                after[target] = ("+" if promote else "") + piece
                if not _checked(after, side):
                    usi = origin + destination + ("+" if promote else "")
                    yield usi, after, captured


def _line_gain(before, after, side):
    """A stationary bishop/rook whose unobstructed destinations increased."""
    for i, piece in enumerate(before):
        if not piece or _side(piece) != side or piece.upper() not in {"B", "R"} or after[i] != piece:
            continue
        def reach(board):
            return {j for j, p in enumerate(board)
                    if (not p or _side(p) != side) and attacks(board, i, j)}
        forward = -1 if side == "sente" else 1
        old, new = reach(before), reach(after)
        if len(new) > len(old) and any((j // 9 - i // 9) * forward >= 0 for j in new - old):
            return sb.piece_name(piece)
    return None


def _purpose(before, after, usi, side, captured=None, *, bot_color=None):
    piece = after[_destination(usi)]
    opponent = "gote" if side == "sente" else "sente"
    if _checked(after, opponent):
        if bot_color == side:
            checking = "相手玉に王手をかけています"
        elif bot_color in {"sente", "gote"}:
            checking = "同志AI玉に王手をかけています"
        else:
            checking = "相手玉に王手をかけています"
        if captured:
            checking = f"{sb.piece_name(sb.demote(captured))}を取りつつ{checking}"
        return checking, 9
    if _checked(before, side) and not _checked(after, side):
        if bot_color == side:
            resolved = "同志AI玉への王手を解消しています"
        elif bot_color in {"sente", "gote"}:
            resolved = "相手玉への王手を解消しています"
        else:
            resolved = "自玉への王手を解消しています"
        return resolved, 8
    if captured:
        return f"{sb.piece_name(sb.demote(captured))}を持ち駒にしています", 6
    if usi.endswith("+"):
        benefit = {"+B": "一歩の縦横移動を加えています",
                   "+R": "一歩の斜め移動を加えています"}.get(
                       piece.upper(), "金と同じ動きに変えています")
        return f"{sb.piece_name(piece)}を作り、{benefit}", 5
    opened = _line_gain(before, after, side)
    if opened:
        return f"{opened}の通り道を開き、その駒を使える範囲を広げています", 4
    if "*" in usi:
        return f"持ち駒の{sb.piece_name(piece)}を投入し、盤上で働かせる形にしています", 3
    return f"{sb.piece_name(piece)}の配置を変える手です", 0


def _can_be_taken(board, target, side):
    opponent = "gote" if side == "sente" else "sente"
    # Only test pieces attacking this square, rather than enumerate every reply.
    for source, piece in enumerate(board):
        if not piece or _side(piece) != opponent or not attacks(board, source, target):
            continue
        after = list(board)
        after[target], after[source] = piece, None
        if not _checked(after, opponent):
            return True
    return False


def _alternative(before, actual, side, *, bot_color=None):
    candidates = []
    for usi, after, captured in board_candidates(before, side):
        if usi == actual:
            continue
        purpose, motif = _purpose(before, after, usi, side, captured, bot_color=bot_color)
        danger = _can_be_taken(after, _destination(usi), side)
        # This only picks an explanatory contrast, never an evaluation of who wins.
        gain = _VALUE.get(sb.demote(captured or "K").upper(), 0)
        risk = _VALUE.get(sb.demote(after[_destination(usi)]).upper(), 0) if danger else 0
        score = (gain - risk, motif, usi[:2] == actual[:2], -abs(_destination(usi) % 9 - 4))
        candidates.append((score, usi, after, purpose, danger))
    if not candidates:
        return "盤上の移動だけでは別候補を確認できず、持ち駒の打ち手は未検討です。"
    _score, usi, after, purpose, danger = max(candidates, key=lambda row: (row[0], row[1]))
    name = sb.notation(usi, side, after[_destination(usi)])
    contrast = "取られる可能性が残ります" if danger else "移動した駒は直後には取られません"
    return f"比較候補は{name}で、{purpose}。{contrast}が、続く応手の読みは必要です。"


def _positions(moves):
    """Refuse a partial kifu or a drifted snapshot, even on the fallback path."""
    if not isinstance(moves, list) or not 1 <= len(moves) <= sb.MAX_MOVES:
        return []
    board, _turn, hands = sb.parse_sfen(sb.STANDARD_START)
    positions = []
    try:
        for n, move in enumerate(moves, 1):
            side = "sente" if n % 2 else "gote"
            if move["n"] != n or move["side"] != side:
                return []
            before = list(board)
            facts = sb.apply_move(board, hands, move["usi"], side)
            if sb.snapshot(board) != move.get("board"):
                return []
            if any(board.count(k) != 1 for k in ("K", "k")):
                return []
            positions.append((before, list(board), facts))
    except (KeyError, TypeError, ValueError, sb.BoardError):
        return []
    return positions


def analysis_cards(moves, start, end, *, bot_color=None):
    """At most three evidence-backed focal points, best explanatory contrast first."""
    positions = _positions(moves)
    if not positions:
        return []
    ranked = []
    for move, (before, after, facts) in zip(moves, positions):
        n, side, usi = move["n"], move["side"], move["usi"]
        if not start <= n <= end:
            continue
        purpose, priority = _purpose(before, after, usi, side, facts["captured"], bot_color=bot_color)
        target = _destination(usi)
        reply = moves[n] if n < len(moves) else None
        recaptured = (reply is not None and reply["side"] != side
                      and "*" not in reply["usi"] and _destination(reply["usi"]) == target)
        if recaptured:
            verb = "取り返され" if facts["captured"] else "取られ"
            cost = "交換の代償もある手です。" if facts["captured"] else "駒を失う代償があった手です。"
            assessment = f"ただし{n + 1}手目{reply['notation']}で{verb}、動かした駒は残りません。{cost}"
            priority += 10
        elif after[target].upper() != "K" and _can_be_taken(after, target, side):
            assessment = "一方、動かした駒は相手が次に取れる位置なので、駒を失う危険があります。"
            priority += 7
        elif priority:
            assessment = "この働きは利点ですが、これだけで形勢の優劣は決まりません。"
        else:
            assessment = "直後の一手で取られない配置ですが、それだけで好手とは断定できません。"
        ranked.append((priority, n, before, purpose, assessment))
    cards = []
    for priority, n, before, purpose, assessment in sorted(ranked, key=lambda x: (-x[0], x[1]))[:3]:
        move = moves[n - 1]
        observation = f"{n}手目{move['notation']}。{purpose}。"
        alternative = _alternative(before, move["usi"], move["side"], bot_color=bot_color)
        cards.append({"focus": n, "observation": observation, "assessment": assessment,
                      "alternative": alternative, "limit": LIMIT,
                      "text": observation + assessment + alternative + LIMIT})
    return cards


def move_check_flags(moves) -> dict:
    """``{move_number: whether that move checks the opponent king}``.

    The flags are derived only after the complete annotated replay matches its
    own per-move snapshots; drifted or partial evidence yields no claims.
    """
    positions = _positions(moves)
    if not positions:
        return {}
    flags = {}
    for move, (_before, after, _facts) in zip(moves, positions):
        opponent = "gote" if move["side"] == "sente" else "sente"
        flags[move["n"]] = _checked(after, opponent)
    return flags


FOUL_LABELS = {
    "invalid_usi": "不正な指し手形式",
    "no_hand_piece": "持っていない駒打ち",
    "occupied_drop": "駒のあるマスへの駒打ち",
    "dead_end_drop": "行き所のない駒打ち",
    "nifu": "二歩",
    "into_check": "王手放置・自殺手",
    "no_own_piece": "自分の駒のない移動元",
    "own_piece": "自分の駒のある移動先",
    "king_capture": "玉を取る手",
    "blocked": "移動経路の遮断",
    "geometry": "駒が動けない方向",
    "promotion": "成りのルール違反",
    "unknown": "ルール違反",
}


def _valid_board(board):
    return isinstance(board, list) and len(board) == 81


def _move_squares(usi):
    if not isinstance(usi, str) or not sb.USI.fullmatch(usi):
        return None, None
    if "*" in usi:
        return None, usi.split("*", 1)[1]
    body = usi[:-1] if usi.endswith("+") else usi
    return body[:2], body[2:4]


def _first_blocker(board, source, target):
    dr, dc = target // 9 - source // 9, target % 9 - source % 9
    if dr != 0 and dc != 0 and abs(dr) != abs(dc):
        return None
    distance = max(abs(dr), abs(dc))
    if distance < 2:
        return None
    step_r, step_c = (dr > 0) - (dr < 0), (dc > 0) - (dc < 0)
    for step in range(1, distance):
        index = (source // 9 + step_r * step) * 9 + source % 9 + step_c * step
        if board[index]:
            return index, board[index]
    return None


def _attacks_unblocked(board, source, target):
    """Movement geometry with ray blockers ignored."""
    piece = board[source]
    if not piece or source == target:
        return False
    dr, dc = target // 9 - source // 9, target % 9 - source % 9
    forward = -1 if _side(piece) == "sente" else 1
    r = dr * forward
    role = piece.upper()
    if role in {"B", "+B"} and abs(dr) == abs(dc):
        return True
    if role in {"R", "+R"} and (dr == 0 or dc == 0):
        return True
    if role == "L" and dc == 0 and r > 0:
        return True
    if role == "+B" and abs(dr) + abs(dc) == 1:
        return True
    if role == "+R" and abs(dr) == abs(dc) == 1:
        return True
    if role in {"G", "+P", "+L", "+N", "+S"}:
        return (r, dc) in {(1, -1), (1, 0), (1, 1), (0, -1), (0, 1), (-1, 0)}
    if role == "P":
        return (r, dc) == (1, 0)
    if role == "N":
        return r == 2 and abs(dc) == 1
    if role == "S":
        return (r, dc) in {(1, -1), (1, 0), (1, 1), (-1, -1), (-1, 1)}
    if role == "K":
        return max(abs(dr), abs(dc)) == 1
    return False


def _candidate_after(board, usi, side):
    after = list(board)
    if "*" in usi:
        role, square = usi.split("*", 1)
        after[_index(square)] = role if side == "sente" else role.lower()
        return after
    promote = usi.endswith("+")
    body = usi[:-1] if promote else usi
    source, target = _index(body[:2]), _index(body[2:4])
    piece = after[source]
    if promote and piece and not piece.startswith("+"):
        piece = "+" + piece
    after[source] = None
    after[target] = piece
    return after


def _foul_notation(before, side, usi):
    from_sq, _to_sq = _move_squares(usi)
    piece = "P"
    if "*" in usi:
        piece = usi[0]
    elif from_sq and _valid_board(before) and before[_index(from_sq)]:
        piece = before[_index(from_sq)]
    try:
        return sb.notation(usi, side, piece)
    except (sb.BoardError, TypeError, ValueError):
        return usi if isinstance(usi, str) else "不明な手"


def _classify_foul(board, side, usi, hands):
    """First server-rule violation visible on the verified public board."""
    if not _valid_board(board) or side not in {"sente", "gote"}:
        return "unknown", "", ""
    if not isinstance(usi, str) or not sb.USI.fullmatch(usi):
        return "invalid_usi", "指し手の形式を確認できなかった", "形式違反として手番が進まなかった"
    from_sq, to_sq = _move_squares(usi)
    target = _index(to_sq)
    if "*" in usi:
        role = usi[0]
        held = hands.get(side, {}) if isinstance(hands, dict) else {}
        if isinstance(held, dict) and held.get(role, 0) < 1:
            return "no_hand_piece", f"持ち駒に{sb.piece_name(role)}がなかった", "駒取りで得た持ち駒の有無を確認する意味がある"
        occupying = board[target]
        if occupying:
            owner = "相手" if _side(occupying) != side else "自分"
            detail = f"打とうとした{_square_ja(to_sq)}に{owner}の{sb.piece_name(occupying)}がいた"
            if owner == "相手":
                meaning = "見えない相手の駒の位置を探る、または確認する意味がある"
            else:
                meaning = "自分の駒が残っている場所を確認する意味がある"
            return "occupied_drop", detail, meaning
        last = "a" if side == "sente" else "i"
        last_two = "ab" if side == "sente" else "hi"
        if (role in {"P", "L"} and to_sq[1] == last) or (role == "N" and to_sq[1] in last_two):
            return "dead_end_drop", f"{_square_ja(to_sq)}では{sb.piece_name(role)}が次に動けない", "行き所のない場所を避ける必要がある"
        if role == "P":
            file_index = target % 9
            own_pawn = "P" if side == "sente" else "p"
            if any(board[row * 9 + file_index] == own_pawn for row in range(9)):
                return "nifu", "同じ筋に自分の歩がすでにあった", "二歩にならない筋を確認する必要がある"
        after = _candidate_after(board, usi, side)
        if _checked(after, side):
            detail = "駒を打った後も自玉に王手が残っていた" if _checked(board, side) else "駒を打った後の自玉が相手の利きに入っていた"
            meaning = "見えない相手の駒の利き、または王手の解除を確認する意味がある"
            return "into_check", detail, meaning
        return "unknown", "公開盤面では反則理由を特定できなかった", "理由を断定せず反則として扱う"

    source = _index(from_sq)
    if source == target:
        return "invalid_usi", "移動元と移動先が同じだった", "形式違反として手番が進まなかった"
    piece = board[source]
    if not piece or _side(piece) != side:
        return "no_own_piece", f"移動元{_square_ja(from_sq)}に自分の駒がなかった", "自分の駒の位置を確認する意味がある"
    occupying = board[target]
    if occupying and _side(occupying) == side:
        return "own_piece", f"移動先{_square_ja(to_sq)}に自分の{sb.piece_name(occupying)}がいた", "自分の駒が残っている場所を確認する意味がある"
    if occupying and sb.demote(occupying).upper() == "K":
        return "king_capture", f"移動先{_square_ja(to_sq)}は相手の玉だった", "玉取りではなく詰みで終局するルールである"
    if not attacks(board, source, target):
        if _attacks_unblocked(board, source, target):
            blocker = _first_blocker(board, source, target)
            if blocker:
                at, blocking = blocker
                owner = "相手" if _side(blocking) != side else "自分"
                detail = f"{_square_ja(from_sq)}から{_square_ja(to_sq)}への経路上の{_square_ja(_square(at))}に{owner}の{sb.piece_name(blocking)}がいた"
                meaning = ("見えない相手の駒に経路を阻まれ、途中に駒があることが判明する"
                           if owner == "相手" else "自分の駒が経路をふさいでいることが分かる")
                return "blocked", detail, meaning
        return "geometry", f"{sb.piece_name(piece)}は{_square_ja(from_sq)}から{_square_ja(to_sq)}へ動けない", "駒の動きと方向を確認する必要がある"
    role = sb.demote(piece).upper()
    promote = usi.endswith("+")
    zone = "abc" if side == "sente" else "ghi"
    rank = to_sq[1]
    last = "a" if side == "sente" else "i"
    last_two = "ab" if side == "sente" else "hi"
    forced = (role in {"P", "L"} and rank == last) or (role == "N" and rank in last_two)
    if promote and (piece.startswith("+") or role not in sb.PROMOTED
                    or not (from_sq[1] in zone or rank in zone)):
        return "promotion", "その場所では成ることができない", "成れる段と駒種を確認する必要がある"
    if not promote and not piece.startswith("+") and forced:
        return "promotion", "行き所のない場所へ成らずに進もうとした", "最奥では成る必要がある"
    after = _candidate_after(board, usi, side)
    if _checked(after, side):
        detail = "指した後も自玉に王手が残っていた" if _checked(board, side) else "指した後の自玉が相手の利きに入っていた"
        meaning = "見えない相手の駒の利きに入った、または王手を外せなかったことが分かる"
        return "into_check", detail, meaning
    return "unknown", "公開盤面では反則理由を特定できなかった", "理由を断定せず反則として扱う"


def explain_foul(before, side, usi, *, bot_color, move_number, hands=None) -> dict:
    """Fact-based explanation of one published foul attempt.

    The text distinguishes observation from interpretation: it says what was
    attempted, which verified board fact made it illegal, and what information
    such an attempt reveals in tsuitate shogi. It does not claim the player's
    private knowledge or intent.
    """
    actor = "同志AI" if side == bot_color else "相手"
    reason, detail, meaning = _classify_foul(before, side, usi, hands)
    reason_label = FOUL_LABELS.get(reason, FOUL_LABELS["unknown"])
    notation = _foul_notation(before, side, usi)
    from_sq, to_sq = _move_squares(usi)
    prefix = f"{move_number}手目の前、" if type(move_number) is int and move_number > 0 else ""
    if detail:
        commentary = f"{prefix}{actor}が{notation}としました。{detail}ため、反則です。"
    else:
        commentary = f"{prefix}{actor}が{notation}としました。反則です。"
    if meaning:
        commentary += f"{meaning}。"
    note = f"{actor} {notation} — {reason_label}（{detail}）"
    return {
        "moveNumber": move_number if type(move_number) is int else 0,
        "side": side,
        "usi": usi,
        "from_sq": from_sq,
        "to_sq": to_sq,
        "notation": notation,
        "actor": actor,
        "reason": reason,
        "reason_label": reason_label,
        "detail": detail,
        "meaning": meaning,
        "commentary": commentary,
        "note": note,
    }


_ENDING_LABELS = {
    "checkmate": "詰み",
    "foul_limit": "反則回数上限負け",
    "resign": "投了",
    "timeout": "時間切れ",
    "disconnect": "切断",
    "stalemate": "ステイルメイト",
    "repetition": "千日手",
    "draw": "引き分け",
    "aborted": "中止",
}


def ending_commentary(moves, terminal, *, bot_color) -> str:
    """Short factual closing line for the final board."""
    terminal = terminal if isinstance(terminal, dict) else {}
    reason = terminal.get("reason") if isinstance(terminal.get("reason"), str) else "unknown"
    outcome = terminal.get("outcome")
    outcome_text = {"win": "同志AIの勝ち", "loss": "同志AIの負け", "draw": "引き分け"}.get(
        outcome, "結果未確定")
    last = moves[-1] if isinstance(moves, list) and moves else None
    notation = last.get("notation") if isinstance(last, dict) else None
    final_phrase = f"最終手{notation}で" if isinstance(notation, str) and notation else "最後の局面で"
    if reason == "checkmate":
        return f"ここで詰みです。{final_phrase}玉の逃げ場がなくなり、{outcome_text}となりました。"
    if reason == "foul_limit":
        return f"ここで反則が10回に達しました。{outcome_text}となりました。"
    if reason == "resign":
        actor = "同志AI" if outcome == "loss" else "相手" if outcome == "win" else "どちらか"
        return f"ここで{actor}の投了です。{outcome_text}となりました。"
    if reason == "timeout":
        actor = "同志AI" if outcome == "loss" else "相手" if outcome == "win" else "どちらか"
        return f"ここで{actor}の時間切れです。{outcome_text}となりました。"
    if reason == "stalemate":
        return "ここでステイルメイトです。合法手がなく、対局は終了しました。"
    if reason == "repetition":
        return "ここで千日手です。同じ局面の繰り返しで対局は終了しました。"
    if reason == "draw":
        return f"ここで対局終了です。{outcome_text}となりました。"
    if reason == "disconnect":
        return f"ここで通信断による終了です。{outcome_text}となりました。"
    if reason == "aborted":
        return "ここで対局は中止になりました。"
    label = _ENDING_LABELS.get(reason, "対局終了")
    return f"ここで{label}です。{outcome_text}となりました。"
