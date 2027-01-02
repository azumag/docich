"""Soren game context adapter for the native comment core (#829 PR-3d).

This module is an optional game-owned provider. The comment core defines the
protocol and never imports this adapter; a host chooses and injects it.
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path
import re
from typing import Mapping

from . import game_profile, paper_corner_profile, soviet_reference
from .contexts import GameContext, normalize_host_mode


SOREN91_GAME_STATE_NOTE = (
    "- いまのメイン画面はソ連ゲーム91(対戦版/メリケンAI)です。このゲームにはスコアの概念がなく、"
    "順位(何人抜きで何位だったか)で振り返ります。本編(ソレンゲーム)のスコア・建国統計は、"
    "いまの画面のゲームのものではないので、91のスコアとして読み上げないこと。"
)

#: 配信ネイティブのコーナー view。ケースの内容は state dir の payload から読む。
MYSTERY_VIEW = "mystery-view"
YOSOU_VIEW = "yosou-view"
WATCH_STREAK_VIEW = "watch-streak-view"
DOUSHI_VIEW = game_profile.DOUSHI_VIEW
MYSTERY_PHASE_LABELS = {
    "intro": "事件発生",
    "investigate": "現場調査",
    "interrogate": "容疑者尋問",
    "deduction": "推理タイム",
    "prediction": "犯人予想",
    "reveal": "答えの開示",
    "done": "おしまい",
}

GAME_BLURBS = {
    "sorengame": "ソ連ゲーム(Unity WebGL)。AIが戦略を改善しながらプレイし、ロシア建国・ソ連建国を目指す",
    "robots": "Robots(bsdgames)。ロボットの追跡を避けるターン制パズル。自動プレイで生き残りを目指す",
    "gnurobots": "GNU Robots。Schemeスクリプトでロボットを動かし、敵や障害物を避けて得点を集める自動プレイの端末ゲーム",
    "twenty48": "2048。4x4の盤でタイルを合体させて2048を目指す自動プレイのスライドパズル",
    "minesweeper": "マインスイーパー。数字のヒントから地雷を推理して安全なマスを開く自動プレイのパズル",
    "sokoban": "倉庫番（Sokoban）。箱をゴールへ押し込む自動プレイのパズル",
    "connect4": "コネクトフォー。7列6段の盤に石を落として4つ並べる自動プレイの対戦ゲーム",
    "astroterm": "astroterm。ターミナルに星空・惑星・星座を描くプラネタリウム。各地の星空を高速アニメーションで映す",
    "chess-tui": "chess-tui。ターミナルで遊べるチェスTUI。同梱の19世紀の名局をオートプレイで再生する",
    "pokete": "Pokete。ターミナルで動くモンスター育成RPG。外部オートプレイヤーが操作して草むら探索やバトルを進める",
    "wumpus": "Hunt the Wumpus。洞窟の臭い・風・コウモリの手がかりを頼りに、矢でWumpusを倒す古典テキストアドベンチャー",
    "awkaster": "awkaster。AWKで書かれたレイキャスターFPS。ダンジョンを探索してモンスターを撃ち、エレベーターを目指す",
    "astra": "Astra 3D。ターミナルで動くASCIIの3D都市探索。自動シティツアーで街並みや車、天候を映す",
    "nethack": "NetHack(CLIローグライク)",
    game_profile.TOIRE_GO: game_profile.TOIRE_GO_BLURB,
    "hanjuku-hero": game_profile.HANJUKU_BLURB,
    game_profile.SPEEDRUN: game_profile.SPEEDRUN_BLURB,
    "paper-view": paper_corner_profile.BLURB,
    game_profile.TSUITATE_VIEW: "AIついたて将棋コーナー。相手の駒が見えない将棋を同志AIが1局指す",
    WATCH_STREAK_VIEW: "連続視聴ランキング。Twitchの視聴記録（watch-streak）で連続視聴回数の上位を発表する",
    DOUSHI_VIEW: game_profile.DOUSHI_BLURB,
    "external-video-view": (
        "特別コーナー。配信者のPCで遊んでいるゲームの映像をOBSから受けて映している。"
        "コメントには応援・プレイの様子・ゲームの印象で答え、画面から分からない仕掛けや数値は創作しない"
    ),
}
ROUTING_NOTE = (
    "- 返答の話題はメイン画面のゲームに合わせる。コメントがソ連ゲームの話"
    "(ソ連建国・スコア・戦略改善)なら、画面が違ってもソレンゲームの話として答える"
)
STATE_LABELS = {
    "MOVE": "プレイ中",
    "WAITING": "待機中",
    "RESULT": "結果画面",
    "GAMEOVER": "ゲームオーバー",
    "START": "開始前",
}
SOREN_CONTEXT_ENV_KEYS = (
    "AB_STATE_FILE",
    "CODEX_WORK_OVERLAY_STATE_FILE",
    "COMMENT_CELEBRATION_HISTORY_ITEMS",
    "COMMENT_OPS_BRIEF_FILE",
    "COMMENT_OPS_BRIEF_ITEMS",
    "COMMENT_OPS_CONTEXT_MAX_CHARS",
    "DOCICH_GAME_SWITCH_CANONICAL_FILE",
    "DOCICH_HANJUKU_CONFIG_FILE",
    "DOCICH_HANJUKU_SPEEDRUN_CONFIG_FILE",
    "GAME_STATE",
    "IMPROVE_STATE_FILE",
    "MIN_GAMES_BEFORE_IMPROVE",
    "PREDICTION_WORKER_PAUSED_FILE",
    "RUSSIA_CREATION_HISTORY_FILE",
    "SOREN_GAME_COUNT_FILE",
    "SOREN_GAME_LIFECYCLE_DIR",
    "SOREN_GAME_STATE_FILE",
    "SOREN_IMPROVE_PAUSED_FILE",
    "SOVIET_CREATION_ARCHIVE_FILE",
    "SOVIET_CREATION_HISTORY_FILE",
    "TMP_HISTORY_DIR",
)


class SorenGameContextProvider:
    """Build the legacy Soren-owned game/ops/celebration context from files."""

    def __init__(self, root: str | Path, env: Mapping[str, str] | None = None):
        self.root = Path(root)
        supplied = env or {}
        self.env = {key: supplied[key] for key in SOREN_CONTEXT_ENV_KEYS if key in supplied}

    def _path(self, name: str, default: str) -> Path:
        raw = self.env.get(name) or default
        path = Path(raw)
        return path if path.is_absolute() else self.root / path

    def _optional_path(self, name: str) -> Path | None:
        raw = self.env.get(name) or ""
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_absolute() else self.root / path

    def build(self, *, host_mode: str, comments_text: str = "") -> GameContext:
        mode = normalize_host_mode(host_mode)
        canonical_path = self._path(
            "DOCICH_GAME_SWITCH_CANONICAL_FILE", "/home/ubuntu/docich/run-soren-live/game_switch.json")
        canonical = self._read_json(canonical_path)
        active = canonical.get("active")
        game = active.get("game") if isinstance(active, dict) else None
        non_soviet_screen = False
        if mode == "soren91":
            game_state = SOREN91_GAME_STATE_NOTE
        elif game == "external-video-view":
            game_state = self._flyhome_state_context(canonical)
            non_soviet_screen = True
        elif game == MYSTERY_VIEW:
            game_state = self._mystery_state_context(canonical_path.parent)
            non_soviet_screen = True
        elif game == YOSOU_VIEW:
            game_state = self._yosou_state_context(canonical_path.parent)
            non_soviet_screen = True
        elif game == WATCH_STREAK_VIEW:
            game_state = self._watch_streak_state_context(canonical_path.parent)
            non_soviet_screen = True
        elif game == DOUSHI_VIEW:
            game_state = self._doushi_state_context(canonical_path.parent)
            non_soviet_screen = True
        elif isinstance(game, str) and game != "sorengame":
            profile = self._game_profile(game, state_dir=canonical_path.parent,
                                         comments_text=comments_text)
            game_state = (
                (profile or {}).get("game_state")
                or game_profile.non_soviet_game_state(game, GAME_BLURBS.get(game, ""))
            )
            non_soviet_screen = True
        else:
            game_state = self._game_state_context()
        if non_soviet_screen:
            # Soviet questions remain routable while another corner owns the
            # screen.  Append only the compact history reference here; the full
            # live-board state stays exclusive to the Soviet screen itself.
            reference = self._soviet_reference_context()
            if reference:
                game_state += "\n\n" + reference
        return GameContext(
            game_state_context=game_state,
            comment_ops_context=self._ops_context(mode),
            celebration_history_context=self._celebration_history_context(),
        )

    def _mystery_state_context(self, state_dir: Path) -> str:
        """Bounded summary of the airing mystery case for comment replies.

        The corner asks the audience to vote on a case; a generic game blurb let
        replies talk past the screen (owner 2026-11-23). Only the published view
        payload is read, every field is bounded, and a missing or malformed
        payload falls back to the static blurb instead of guessing.
        """
        fallback = game_profile.non_soviet_game_state(
            MYSTERY_VIEW, GAME_BLURBS.get(MYSTERY_VIEW, ""))
        try:
            payload = self._read_json(state_dir / "mystery_view.json")
        except Exception:
            return fallback
        case = payload.get("case") if isinstance(payload, dict) else None
        if not isinstance(case, dict):
            return fallback

        def bounded(value, limit: int) -> str:
            return value.strip()[:limit] if isinstance(value, str) else ""

        phase = bounded(payload.get("phase"), 24)
        victim = bounded(case.get("victim"), 40)
        place = bounded(case.get("place"), 40)
        rows = case.get("suspects") if isinstance(case.get("suspects"), list) else []
        names = []
        for row in rows[:5]:
            if not isinstance(row, dict):
                continue
            name, role = bounded(row.get("name"), 24), bounded(row.get("role"), 16)
            if name:
                names.append(f"{name}（{role}）" if role else name)
        if not (victim or place or names):
            return fallback
        parts = ["- いまはAI探偵ミステリーのコーナー中です。"]
        if victim or place:
            parts.append(f"事件: {victim or '被害者不明'}が{place or '場所未明'}で巻き込まれた事件。")
        if names:
            parts.append("容疑者: " + "、".join(names) + "。")
        label = MYSTERY_PHASE_LABELS.get(phase)
        if label:
            parts.append(f"いまの段階: {label}。")
        parts.append("視聴者はアンケートで尋問先や犯人を投票します。画面に無い設定や真相は創作しないこと。")
        return "".join(parts)[:600]

    def _yosou_state_context(self, state_dir: Path) -> str:
        """Bounded summary of the airing prediction corner for comment replies.

        The corner ranks viewers by hit rate; without it replies fell back to a
        generic blurb unrelated to the board (owner 2026-11-23, same class as the
        mystery corner). Only the public leaderboard file is read and every
        value is bounded; a missing or malformed ledger keeps the static blurb.
        """
        fallback = game_profile.non_soviet_game_state(
            YOSOU_VIEW, GAME_BLURBS.get(YOSOU_VIEW, ""))
        try:
            from .. import prediction_leaderboard as leaderboard

            ledger_path = state_dir / leaderboard.FILE
            # The shared loader intentionally treats a missing ledger as an empty one
            # for board views. Comment replies must distinguish "not initialized" from
            # a real, initialized ledger with zero settled rounds.
            if ledger_path.is_symlink() or not ledger_path.is_file():
                return fallback
            ledger = leaderboard.load(ledger_path)
            boards = leaderboard.boards(ledger)
            counts = leaderboard.stats(ledger)
        except Exception:
            return fallback
        rows = boards.get("hit_rate") if isinstance(boards, dict) else None
        rows = rows if isinstance(rows, list) else []
        # Keep each fact on its own line: downstream context sanitization is
        # line-oriented, so a display name must not share the count's line.
        parts = ["- いまは予想王のコーナー中です。チャンネルポイント予想の結果を発表しています。"]
        parts.append(f"確定した予想は{counts.get('rounds') or 0}件。")
        if rows:
            top = rows[0] if isinstance(rows[0], dict) else {}
            name = top.get("user_name") or top.get("user_login") or ""
            name = " ".join(name.split())[:24] if isinstance(name, str) else ""
            if name:
                rounds = top.get("rounds") if type(top.get("rounds")) is int else 0
                hits = top.get("hits") if type(top.get("hits")) is int else 0
                parts.append(f"的中率トップは同志{name}（{rounds}回中{hits}回）。")
        parts.append("画面に無い数字や順位は創作しないこと。")
        return "\n".join(parts)[:600]

    def _watch_streak_state_context(self, state_dir: Path) -> str:
        """Bounded summary of the airing watch-streak ranking for replies."""
        fallback = game_profile.non_soviet_game_state(
            WATCH_STREAK_VIEW, GAME_BLURBS.get(WATCH_STREAK_VIEW, ""))
        try:
            from .. import watch_streak_leaderboard as leaderboard

            ledger = leaderboard.load(state_dir / leaderboard.FILE)
            rows = leaderboard.ranking(ledger, limit=3)
            counts = leaderboard.stats(ledger)
        except Exception:
            return fallback
        parts = ["- いまは連続視聴ランキングのコーナー中です。Twitchの視聴記録を集計しています。"]
        parts.append(f"記録済みの視聴者は{counts.get('viewers') or 0}名。")
        for row in rows:
            name = " ".join(str(row.get("user_name") or "").split())[:24]
            streak = row.get("streak") if type(row.get("streak")) is int else 0
            if name:
                parts.append(f"{row.get('rank')}位は同志{name}（{streak}連続視聴）。")
        parts.append("画面に無い数字や順位は創作しないこと。")
        return "\n".join(parts)[:600]

    def _doushi_state_context(self, state_dir: Path) -> str:
        """Use the same bounded ranking summary as the live comment profile launcher."""
        return game_profile.doushi_game_state(state_dir)

    def _flyhome_state_context(self, canonical: dict) -> str:
        """Measured facts only: the screen is the streamer's real play, not data we hold."""
        canonical_path = self._path(
            "DOCICH_GAME_SWITCH_CANONICAL_FILE", "/home/ubuntu/docich/run-soren-live/game_switch.json")
        corner = self._read_json(canonical_path.with_name("external_video_corner.json"))
        # The WebUI settings live next to the canonical in the docich state dir.
        from ..special_corner import load_settings

        settings = load_settings(canonical_path.parent)
        started = corner.get("started_at")
        elapsed = ""
        if isinstance(started, (int, float)) and corner.get("status") == "active":
            minutes = int((time.time() - started) // 60)
            if 0 <= minutes < 24 * 60:
                elapsed = f"このコーナーは開始から約{minutes}分経過。"
        description = " ".join(line.strip() for line in settings["comment_prompt"].split("\n") if line.strip())
        return (
            f"現在のメイン画面: {settings['title']}(特別コーナー)。" + elapsed
            + GAME_BLURBS["external-video-view"] + "。"
            + (f"コーナーの説明: {description}。" if description else "")
            + "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
            "いま何面かやプレイの詳しい状況はこのメモにありません。分からないときは分からないと答え、"
            "『画面を見てね』『応援してるよ』のように視聴者と一緒に見守る言い方にしてください。"
            "目標を達成したらコーナーが終わり、感想を話す流れです。数値や仕掛けを推測で補わないでください。"
        )

    def _read_json(self, path: Path | None) -> dict:
        if path is None:
            return {}
        try:
            value = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _read_scores(path: Path) -> list[int]:
        scores = []
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return scores
        for raw in lines:
            cols = raw.strip().split("\t")
            if not cols:
                continue
            try:
                scores.append(int(cols[-1]))
            except Exception:
                continue
        return scores

    @staticmethod
    def _read_creation_entries(path: Path) -> list[dict]:
        rows = []
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return rows
        for raw in lines:
            cols = raw.strip().split("\t")
            if len(cols) < 5:
                continue
            _iso_ts, local_ts, game_num, score, turns = cols[:5]
            try:
                game_num_value = int(game_num)
            except Exception:
                game_num_value = None
            try:
                score_value = int(score)
            except Exception:
                score_value = None
            try:
                turns_value = int(turns)
            except Exception:
                turns_value = None
            rows.append({
                "local_ts": local_ts.strip(),
                "game_num": game_num_value,
                "score": score_value,
                "turns": turns_value,
            })
        return rows

    @staticmethod
    def _fmt_int(value) -> str:
        if value is None:
            return "不明"
        try:
            return f"{int(value)}"
        except Exception:
            return "不明"

    @staticmethod
    def _summarize_scores(scores: list[int]) -> str:
        if not scores:
            return "score_history.txt は未取得"
        total = len(scores)
        ordered = sorted(scores)
        recent12 = scores[-12:]
        recent50 = scores[-50:]
        recent200 = scores[-200:]
        recent1000 = scores[-1000:]
        parts = [
            f"終了スコア履歴件数={total}",
            f"全体平均={sum(scores) / total:.0f}",
            f"全体中央値={statistics.median(scores):.0f}",
            f"全体最高={max(scores)}",
            f"全体p90={ordered[max(0, min(total - 1, int(total * 0.90) - 1))]}",
            f"直近終了スコア={scores[-1]}",
            f"直近12平均={sum(recent12) / len(recent12):.0f}",
            f"直近12最高={max(recent12)}",
        ]
        if len(recent50) >= 2:
            parts.extend((f"直近50平均={sum(recent50) / len(recent50):.0f}",
                          f"直近50中央値={statistics.median(recent50):.0f}"))
        if len(recent200) >= 2:
            parts.append(f"直近200平均={sum(recent200) / len(recent200):.0f}")
        if len(recent1000) >= 2:
            parts.append(f"直近1000平均={sum(recent1000) / len(recent1000):.0f}")
        return ", ".join(parts)

    @staticmethod
    def _summarize_creation(label: str, entries: list[dict], score_history_count: int) -> str:
        if not entries:
            return f"{label}: total=0, 直近なし"
        total = len(entries)
        latest = entries[-1]
        known_game_numbers = [row["game_num"] for row in entries if row["game_num"] is not None]
        latest_known_game = max(known_game_numbers) if known_game_numbers else None
        parts = [f"{label}: total={total}", f"直近={latest['local_ts'] or '不明'}"]
        if latest["game_num"] is not None:
            parts.append(f"Game#{latest['game_num']}")
            if score_history_count and score_history_count >= latest["game_num"]:
                parts.append(f"そこから約{score_history_count - latest['game_num']}ゲーム経過")
        if latest["score"] is not None:
            parts.append(f"score={latest['score']}")
        if latest["turns"] is not None:
            parts.append(f"turns={latest['turns']}")
        if score_history_count:
            parts.append(f"score_history件数基準の通算率目安={total / score_history_count * 100:.2f}%")
        if latest_known_game:
            for window in (100, 500, 1000):
                recent = [row for row in entries if row["game_num"] is not None
                          and row["game_num"] > latest_known_game - window]
                parts.append(f"履歴Game#基準の直近{window}ゲーム内={len(recent)}回")
        return ", ".join(parts)

    def _soviet_reference_context(self) -> str:
        history_dir = self.env.get("TMP_HISTORY_DIR") or "tmp/history"
        # Match the legacy score-history contract exactly: this file is fixed
        # relative to the Soren root and must not follow worker-only overrides.
        try:
            return soviet_reference.build_reference(
                self.root / "score_history.txt",
                self._path("RUSSIA_CREATION_HISTORY_FILE", f"{history_dir}/russia_creation_history.tsv"),
                self._path("SOVIET_CREATION_HISTORY_FILE", f"{history_dir}/soviet_creation_history.tsv"),
            )
        except Exception:
            # The reference is additive context.  As in the legacy shell path,
            # a broken local history file must not break comment generation.
            return ""

    def _game_state_context(self) -> str:
        game_state_file = self._path("GAME_STATE", "game_state.json")
        try:
            game_state = json.loads(game_state_file.read_text(encoding="utf-8"))
        except Exception:
            return "（game_state.json を読めませんでした）"

        state = game_state.get("state", "?")
        score = game_state.get("score")
        record = game_state.get("record", 0)
        make_soren_count = game_state.get("makeSorenCount")
        piece_count = game_state.get("pieceCount")
        pieces = game_state.get("pieces") if isinstance(game_state.get("pieces"), list) else []
        type_counts: dict[int, int] = {}
        max_type = None
        for piece in pieces:
            try:
                piece_type = int(piece.get("type"))
            except Exception:
                continue
            type_counts[piece_type] = type_counts.get(piece_type, 0) + 1
            max_type = piece_type if max_type is None else max(max_type, piece_type)
        top_types = sorted(type_counts.items(), key=lambda item: (-item[0], item[1]))[:6]
        top_type_text = ", ".join(f"type{piece_type}x{count}" for piece_type, count in top_types) \
            if top_types else "盤面ピース情報なし"
        next_piece = game_state.get("next") if isinstance(game_state.get("next"), dict) else {}
        next_next_piece = game_state.get("nextNext") if isinstance(game_state.get("nextNext"), dict) else {}

        history_dir = self.env.get("TMP_HISTORY_DIR") or "tmp/history"
        # The legacy helper reads this fixed file relative to ELOOP_LIB_DIR;
        # do not accidentally honor a worker-only SCORE_HISTORY_FILE override.
        scores = self._read_scores(self.root / "score_history.txt")
        russia = self._read_creation_entries(self._path(
            "RUSSIA_CREATION_HISTORY_FILE", f"{history_dir}/russia_creation_history.tsv"))
        soviet = self._read_creation_entries(self._path(
            "SOVIET_CREATION_HISTORY_FILE", f"{history_dir}/soviet_creation_history.tsv"))
        try:
            prediction_cycle_games = max(1, int(self.env.get("MIN_GAMES_BEFORE_IMPROVE") or "12"))
        except Exception:
            prediction_cycle_games = 12
        total_games = len(scores)
        cycle_completed = total_games % prediction_cycle_games if total_games else None
        cycle_position = cycle_completed + 1 if cycle_completed is not None else None

        lines = [
            "ライブ局面は生成から読み上げまでにズレやすい。返答の中心は終了ゲーム履歴・建国履歴の全体統計に置くこと。",
            f"ライブ状態補助: state={state}({STATE_LABELS.get(str(state), '不明')}), snapshot_score={self._fmt_int(score)}, record={self._fmt_int(record)}, makeSorenCount={self._fmt_int(make_soren_count)}, pieceCount={self._fmt_int(piece_count)}",
            f"ライブ盤面補助: next=type{next_piece.get('type', '?')}, nextNext=type{next_next_piece.get('type', '?')}, 最大type={self._fmt_int(max_type)}, 上位type={top_type_text}",
            f"全体スコア統計: {self._summarize_scores(scores)}",
        ]
        if cycle_position is not None:
            lines.append(f"予想サイクル目安: score_history基準で{prediction_cycle_games}ゲーム中{cycle_position}ゲーム目相当（完了済み {cycle_completed}/{prediction_cycle_games}）")
        lines.extend((
            "全体建国統計: " + self._summarize_creation("ロシア建国", russia, total_games),
            "全体建国統計: " + self._summarize_creation("ソ連建国", soviet, total_games),
            "返答ルール: スコア進捗・建国回数・状態を聞かれたら、まず全体統計と直近ウィンドウ統計を使う。ライブ局面の snapshot_score や盤面補助は、今この瞬間の断定ではなく補足としてだけ扱う。数字が無い時だけ不明と言い、推測で回数やスコアを作らない。",
        ))
        return "\n".join(lines)

    def _env_switches(self) -> tuple[str, str]:
        env_file = self.root / ".env"
        if not env_file.is_file():
            return "", ""
        values = {"SOREN91_ENABLED": "", "SOREN91_DAILY_ENABLED": ""}
        try:
            with env_file.open(encoding="utf-8", errors="ignore") as stream:
                for raw in stream:
                    raw = raw.rstrip("\r\n")
                    for key in values:
                        match = re.fullmatch(rf"{key}=([01])[ \t\v\f]*", raw)
                        if match:
                            values[key] = match.group(1)
        except Exception:
            return "", ""
        return values["SOREN91_ENABLED"], values["SOREN91_DAILY_ENABLED"]

    def _ops_context(self, host_mode: str) -> str:
        max_chars = self._bounded_int("COMMENT_OPS_CONTEXT_MAX_CHARS", 1200, minimum=200)
        brief_items = self._bounded_int("COMMENT_OPS_BRIEF_ITEMS", 3, minimum=0)
        canonical = self._read_json(self._path(
            "DOCICH_GAME_SWITCH_CANONICAL_FILE", "/home/ubuntu/docich/run-soren-live/game_switch.json"))
        active = canonical.get("active")
        current_game = str(active.get("game") or "").strip() if isinstance(active, dict) else ""
        profile = None if host_mode == "soren91" or not current_game else self._game_profile(
            current_game, state_dir=self._path(
                "DOCICH_GAME_SWITCH_CANONICAL_FILE",
                "/home/ubuntu/docich/run-soren-live/game_switch.json",
            ).parent)
        profile_blurb = ""
        if isinstance(profile, dict) and profile.get("game") == current_game:
            candidate = profile.get("blurb")
            if (isinstance(candidate, str) and candidate.strip()
                    and len(candidate) <= game_profile.PROFILE_BLURB_LIMIT and "\n" not in candidate):
                profile_blurb = candidate.strip()

        lifecycle_dir = self._path("SOREN_GAME_LIFECYCLE_DIR", "tmp/state/game_lifecycle")
        request = self._read_json(lifecycle_dir / "request.json")
        acknowledgement = self._read_json(lifecycle_dir / "ack.json")
        lifecycle_status = ""
        if request.get("request_id") and isinstance(acknowledgement, dict):
            lifecycle_status = str(acknowledgement.get("status") or "")

        lines: list[str] = []
        if host_mode == "soren91":
            lines.append("- いまメイン画面はメリケンAIのソ連ゲーム91(対戦版)")
        else:
            if current_game:
                blurb = profile_blurb or GAME_BLURBS.get(current_game, "")
                lines.append("- いまのメイン画面: " + current_game + (f" — {blurb}" if blurb else ""))
            elif lifecycle_status == "stopped":
                lines.append("- いまのメイン画面: ゲーム切替後の準備中(旧ソレンゲームは停止済み)")
            elif lifecycle_status in ("boundary", "stopping"):
                lines.append("- いまのメイン画面: ソレンゲーム(ただいま切替手続き中)")
            else:
                lines.append("- いまのメイン画面: ソレンゲーム(docich管理外で継続中)")
            lines.append(ROUTING_NOTE)
            if lifecycle_status == "boundary":
                lines.append("- 切替手続き: ソ連ゲームの試合境界を確認済み、資源停止は明示stop待ち")
            elif lifecycle_status == "stopping":
                lines.append("- 切替手続き: ソレンゲームの資源を停止している(間もなく次のゲームへ)")
            elif lifecycle_status == "stopped":
                game_state = self._read_json(self._path("SOREN_GAME_STATE_FILE", "game_state.json"))
                score = game_state.get("score")
                count_file = self._path("SOREN_GAME_COUNT_FILE", "game_count.txt")
                try:
                    count = count_file.read_text(encoding="utf-8", errors="ignore").strip()
                except Exception:
                    count = ""
                extra = ""
                if isinstance(score, (int, float)):
                    extra = f" 最終試合score={int(score)}"
                    if count.isdigit():
                        extra += f" / 通算{count}試合"
                lines.append("- 切替完了: ソレンゲームは停止済み(" + extra.strip() + ")。ソ連ゲームの話は過去形で答える")
            elif lifecycle_status == "timeout":
                lines.append("- 切替要求は期限切れ: ソレンゲームを継続")
            elif lifecycle_status == "failed":
                lines.append("- 切替手続きは失敗: 旧ゲームを継続(復旧待ち)")

        work = self._read_json(self._optional_path("CODEX_WORK_OVERLAY_STATE_FILE"))
        if work.get("active"):
            title = str(work.get("title") or "").strip()
            body = str(work.get("body") or "").strip()
            text = " / ".join(part for part in (title, body) if part)[:140]
            if text:
                lines.append("- 画面右上の作業中バナー(視聴者にも見えている): " + text)
        else:
            lines.append("- 画面右上の作業中バナー: 出ていない(いま人手の作業はしていない)")

        improve_file = self._optional_path("IMPROVE_STATE_FILE")
        ab_file = self._path("AB_STATE_FILE", "tmp/state/ab_state.json")
        improve_paused = self._path("SOREN_IMPROVE_PAUSED_FILE", "tmp/state/improve_daemon.paused").exists()
        improve = self._read_json(improve_file)
        improve_status = str(improve.get("status") or "").strip().lower()
        if improve_paused:
            lines.append("- ソ連ゲームの戦略改善: 手動休止中(オペレーターの指示で停止。再開までは動かない)")
        elif improve_status and improve_status not in ("idle", "done", "finished"):
            phase = str(improve.get("phase") or "").strip()[:40]
            lines.append("- 中華AIの戦略改善: 実行中" + (f"({phase})" if phase else ""))
        else:
            lines.append("- 中華AIの戦略改善: 待機中(いまは改善に入っていない)")

        if host_mode != "soren91" and not (current_game and current_game != "sorengame"):
            soren91_enabled, soren91_daily_enabled = self._env_switches()
            if soren91_enabled == "0":
                lines.append("- メリケンAI(ソ連ゲーム91)はいま停止中で登場しない")
            elif soren91_daily_enabled == "1":
                lines.append("- メリケンAIは待機中(戦略改善中の代打と1日1回の枠で登場)")
            else:
                lines.append("- メリケンAIは待機中(戦略改善に入った時だけ登場)")

        ab = self._read_json(ab_file)
        ab_games = ab.get("games_recorded")
        if isinstance(ab_games, int) and ab_games >= 0:
            lines.append(f"- 戦略のA/B比較を実施中: 2つの戦略を1試合ずつ交互に走らせて比較している(記録済み{ab_games}試合)")

        prediction_paused = self._path("PREDICTION_WORKER_PAUSED_FILE", "tmp/state/prediction_worker.paused").exists()
        if prediction_paused:
            lines.append("- チャネルポイント予想(サナエトークン): いまは停止中。動いている前提で案内しない")

        brief_path = self._path("COMMENT_OPS_BRIEF_FILE", "prompts/ops_brief.md")
        brief = []
        try:
            for raw in brief_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                item = raw.strip()
                if not item or item.startswith("#"):
                    continue
                item = item.lstrip("-*・ ").strip()
                if not item:
                    continue
                brief.append(item[:70])
                if len(brief) >= brief_items:
                    break
        except Exception:
            brief = []
        if brief and brief_items:
            lines.append("- 直近の裏側の改修(聞かれたときだけ噛み砕いて話す): " + " / ".join(brief))

        output = "\n".join(lines).strip() or "(運用状況メモなし)"
        if len(output) > max_chars:
            output = output[:max_chars].rstrip() + "…"
        if profile and profile.get("ops_lines"):
            # 文字数上限は既存の行にだけ掛け、説明は切らない（メイン画面行・ルーティング行の直後へ入れる）。
            head = output.split("\n")
            output = "\n".join(head[:2] + profile["ops_lines"] + head[2:])
        return output

    def _game_profile(self, game: str, *, state_dir: Path | None = None,
                      comments_text: str = "") -> dict | None:
        """The docich-owned replacement profile for ``game`` (``None`` when it has none)."""
        # The provider's env is an allowlist: pass the config path explicitly, never via os.environ.
        # Each Hanjuku corner reads its own config; other profiles ignore the value.
        if game == game_profile.SPEEDRUN:
            config = self._path("DOCICH_HANJUKU_SPEEDRUN_CONFIG_FILE",
                                str(game_profile.REPO_SPEEDRUN_CONFIG))
        else:
            config = self._path("DOCICH_HANJUKU_CONFIG_FILE", str(game_profile.REPO_HANJUKU_CONFIG))
        return game_profile.build(game, config=config, state_dir=state_dir,
                                  comments_text=comments_text)

    def _celebration_history_context(self) -> str:
        history_dir = self.env.get("TMP_HISTORY_DIR") or "tmp/history"
        russia_file = self._path(
            "RUSSIA_CREATION_HISTORY_FILE", f"{history_dir}/russia_creation_history.tsv")
        soviet_file = self._path(
            "SOVIET_CREATION_HISTORY_FILE", f"{history_dir}/soviet_creation_history.tsv")
        archive_file = self._path(
            "SOVIET_CREATION_ARCHIVE_FILE", "data/soviet_creation_history.tsv")
        limit = self._bounded_int("COMMENT_CELEBRATION_HISTORY_ITEMS", 12, minimum=1)

        def read_entries(path: Path) -> list[tuple[str, str, str, str]]:
            entries = []
            try:
                rows = path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                return entries
            for raw in rows:
                cols = raw.rstrip("\r\n").split("\t")
                if len(cols) < 5:
                    continue
                _iso_ts, local_ts, game_num, score, turns = cols[:5]
                entries.append((local_ts.strip(), game_num.strip(), score.strip(), turns.strip()))
            return entries

        def merge_entries(*paths: Path) -> list[tuple[str, str, str, str]]:
            rows = []
            seen = set()
            for path in paths:
                for row in read_entries(path):
                    key = row[:3]
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append(row)
            return rows

        def render_block(label: str, rows: list[tuple[str, str, str, str]]) -> str:
            if not rows:
                return f"{label}:\n- まだ履歴なし"
            output = [f"{label}: 累計{len(rows)}回"]
            for local_ts, game_num, score, turns in reversed(rows[-limit:]):
                parts = [local_ts]
                if game_num:
                    parts.append(f"Game#{game_num}")
                if score:
                    parts.append(f"score={score}")
                if turns:
                    parts.append(f"turns={turns}")
                output.append("- " + " / ".join(parts))
            return "\n".join(output)

        return "\n\n".join((
            render_block("ロシア建国", merge_entries(russia_file)),
            render_block("ソ連建国", merge_entries(archive_file, soviet_file)),
        ))

    def _bounded_int(self, name: str, default: int, *, minimum: int) -> int:
        try:
            return max(minimum, int(self.env.get(name) or default))
        except Exception:
            return default
