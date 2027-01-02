"""Game-owned comment prompt profile: docich is the single source of truth.

The live comment worker (Soren ``broadcast/comment.sh``) builds its prompt for
the Soviet game. While another game owns the main screen, the Soviet persona
sentence, Soviet score statistics and Soviet UI memo are wrong for the viewer.
This module owns the game-specific replacements; the shell only applies them
through the narrow, fail-open launcher ``bin/docich-comment-profile``.

Only the existing prompt slots are replaced (persona sentence, game state,
UI memo, operational memo). The prompt templates are not touched here.

Every sentence below is either an existing production sentence moved here
(radio persona replacement, non-Soviet game state note) or the explanation of
how the Hanjuku bot works that the owner specified, bounded static rules reviewed
from published game sources, corner intros already configured in ``config/games``,
fixed public identities of production broadcast-native views, plus bounded facts
measured from the currently active runtime.
Nothing unmeasured about the screen layout is stated.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
import sqlite3
import time
from pathlib import Path

from .. import hanjuku_family, hanjuku_finale
# ``naming.GAME_NAME_PATTERN`` is the canonical game-switch shape.  It allows
# underscores because production view names include ``information_engineering``;
# narrowing the comment profile to hyphens would silently restore the unsafe
# Soviet fallback for exactly that corner.
from ..naming import GAME_NAME_PATTERN as _CONFIG_GAME_NAME_RE
from . import (hanjuku_glossary, paper_corner_profile, trpg_corner_profile,
               tsuitate_corner_profile)

SCHEMA = 1
HANJUKU = "hanjuku-hero"
HANJUKU_BLURB = "半熟英雄(SFCエミュレータ)"
SPEEDRUN = hanjuku_family.SPEEDRUN
SPEEDRUN_BLURB = "半熟英雄 スピードランチャレンジ(SFCエミュレータ、BOTがクリアタイムの短縮に挑戦中)"
PAPER = paper_corner_profile.PAPER_VIEW
TSUITATE_VIEW = tsuitate_corner_profile.TSUITATE_VIEW
TRPG_VIEW = trpg_corner_profile.TRPG_VIEW
TRPG_BLURB = "参加型TRPG・推理コーナー。視聴者投票で短い推理劇を進める"
DOUSHI_VIEW = "doushi-view"
DOUSHI_BLURB = "同志カード大賞のコーナー（同志カードの成績ランキング）"
MYSTERY_VIEW = "mystery-view"
YOSOU_VIEW = "yosou-view"
WATCH_STREAK_VIEW = "watch-streak-view"
WEATHER_VIEW = "weather-view"
JIJI_NEWS_VIEW = "jiji-news-view"
LAWSIM_VIEW = "lawsim-view"
STOCK_PAPER_VIEW = "stock-paper-view"
FX_PAPER_VIEW = "fx-paper-view"
OTHELLO_VIEW = "othello-view"
MYSTERY_PHASE_LABELS = {
    "intro": "事件発生",
    "investigate": "現場調査",
    "interrogate": "容疑者尋問",
    "deduction": "推理タイム",
    "prediction": "犯人予想",
    "reveal": "答えの開示",
    "done": "おしまい",
}
DOUSHI_RULES_EN = (
    "There is no separate rules memo for this ranking corner. Use only the measured "
    "ranking facts in the game-state context; never invent card rules or rankings."
)
DOUSHI_RULES_JA = (
    "【同志カード大賞コーナー】\n"
    "このコーナーのカードルールのメモはありません。ゲーム状態メモにある実測ランキングだけを使い、"
    "カードのルールや順位を推測で補わないこと。"
)

TOIRE_GO = "toire-go"
TOIRE_GO_URL = "https://toire-7684c.web.app/1and2/main.html"
TOIRE_GO_BLURB = f"トイレへGO(ブラウザゲーム、公開ページ: {TOIRE_GO_URL})"
# These control facts come from the published HSP source reviewed by the
# gameplay brain.  They intentionally stay basic: the live screenshot distance,
# lane position and attempt result are not available to this prompt builder.
TOIRE_GO_RULES_EN = (
    "【Current Game Rules (トイレへGO)】\n"
    "Toire he Go is a browser action game. Move the runner who urgently needs a toilet, "
    "avoid pedestrians, cars and other obstacles, and reach the toilet. Arrow keys or WASD move, "
    "Space jumps, and Shift accelerates; horizontal movement remains possible during a jump. "
    "In this broadcast a deterministic bot observes the browser canvas and sends the same "
    "keyboard inputs automatically; it is not a text game and viewers are not controlling "
    "the runner through chat. Never explain it with the Soviet game's rules (countries, "
    "merging, score). When explaining the game or how to play it, include the public page "
    f"URL {TOIRE_GO_URL} exactly once. Do not invent current screen details, unconfirmed "
    "wins or losses, or detailed mechanics missing from this memo; answer naturally within "
    "confirmed facts."
)
TOIRE_GO_RULES_JA = (
    "\t【現在のゲームの基本ルール（トイレへGO）】\n"
    "\t- ブラウザで動くアクションゲーム。漏れそうな主人公を操作し、通行人・車などの障害物を避けながらトイレを目指す\n"
    "\t- 矢印キーかWASDで移動、Spaceでジャンプ、Shiftで加速。ジャンプ中も左右移動できる\n"
    "\t- この配信ではAIがブラウザ画面を観測して自動操作している。テキストベースゲームではなく、視聴者チャット操作ではない\n"
    "\t- ソ連ゲームの国・併合・得点のルールで説明しないこと。現在の画面詳細や未確認の勝敗、メモにない細かい仕様は推測で作らず、確認できる事実の範囲で自然に答えること\n"
    f"\t- ゲーム内容や遊び方を説明するときは、公開ページ {TOIRE_GO_URL} を必ず1回だけ添えること"
)
TOIRE_GO_UI_MEMO = (
    "【現在のメイン画面（トイレへGO）】ブラウザゲームをAIが自動操作しています。"
    f"公開ページは {TOIRE_GO_URL} です。"
    "残り距離・位置・勝敗などの逐次状況はこのメモにないため、推測で補わないこと。"
)
# The shared non-Soviet suffix mentions battles; this corner has none, so the
# same fail-closed contract is written with the toilet game's actual unknowns.
TOIRE_GO_GAME_STATE = (
    f"現在のメイン画面: {TOIRE_GO} — {TOIRE_GO_BLURB}。"
    "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません。"
    "現在の位置・残り距離・障害物・勝敗など、メモにない細部は推測で補わず、"
    "確認できる事実の範囲で自然に答えてください。"
)
TOIRE_GO_OPS_LINES = (
    "- 【トイレへGO BOTの仕組み】視聴者がBOTの動き方やAI操作を聞いたときだけ使う。"
    "画面キャプチャの固定色・位置を読み、決まったルールでキーを送る決定的BOTで、"
    "LLMがリアルタイムに操作しているわけではない",
)

# Fixed public one-line descriptions for views that do not have a
# ``config/games/<game>.toml`` entry.  They intentionally state only the corner
# identity and broad subject already exposed in rotation metadata or the public
# view implementation; generated content, live scores, control authority and
# current screen details remain unknown to this prompt builder.
# ``external-video-view`` is included only with its fixed delivery mechanism
# and a pointer to the dynamic memo, not with the currently airing
# special-corner title.
VIEW_PROFILE_BLURBS = {
    "weather-view": "天気予報コーナー。日本各地の天気予報を紹介する",
    "jiji-news-view": "時事ニュースコーナー。重要な話題をスライドで解説する",
    "yosou-view": "予想王コーナー。チャネルポイント予想の成績ランキングを発表する",
    "watch-streak-view": "連続視聴ランキング（Twitchの視聴記録で集計した連続視聴回数の上位を発表）",
    "mystery-view": "AI探偵ミステリー。視聴者参加型の1話完結推理コーナー",
    "lawsim-view": "共産主義法律シミュレーター。法律事例のシミュレーションを表示する",
    "research-paper-view": "研究論文紹介コーナー。検証済みの論文を解説する",
    "ai-civilization-observer-view": "AI文明観察日記。シミュレーションの変化を観察して解説する",
    "world-history-view": "世界史コーナー。歴史上の出来事を解説する",
    "engineering-view": "工学コーナー。工学の仕組みや構造を解説する",
    "information_engineering-view": "情報工学コーナー。計算機や情報システムの仕組みを解説する",
    "electronics-view": "電子工学コーナー。電子回路や部品の仕組みを解説する",
    "architecture-view": "建築コーナー。建築物や構造を解説する",
    "international-politics-view": "国際政治コーナー。国際関係の出来事を解説する",
    "physics-view": "物理学コーナー。物理の法則や現象を解説する",
    "english-view": "英語学習コーナー。英語の語彙や表現を解説する",
    "geography-world-view": "世界地理コーナー。地域や地形の話題を解説する",
    "mega-infrastructure-view": "メガインフラコーナー。大規模インフラの仕組みを解説する",
    "meriken-economics-view": "経済コーナー。米国経済の問いをデータとモデルで解説する",
    "meriken-business-view": "ビジネスコーナー。米国の商売や収益モデルを解説する",
    "math-view": "数学コーナー。数学の問いを小さな例とモデルで解説する",
    "stock-paper-view": "株ペーパートレードコーナー。仮想資金で株式を売買する様子を観察する",
    "fx-paper-view": "FXペーパートレードコーナー。仮想資金で為替を売買する様子を観察する",
    "othello-view": "参加型オセロコーナー。視聴者とAIのオセロ対局を表示する",
    "puyo-view": "連鎖パズル対戦コーナー。4つ揃えて消えるパズルの対局結果を表示する",
    # The special corner is not a fixed broadcast-native view, but the shell
    # needs the same fail-closed non-Soviet profile while its dynamic title and
    # description come from ``special_corner_memo.md``.  Keep that indirection
    # explicit instead of copying the current title into a static profile.
    "external-video-view": (
        "特別コーナー。配信者のPCで遊んでいるゲームの映像をOBSから受けて映している。"
        "内容はコメントUIメモの特別コーナー節を見る。画面から分からない仕掛けや数値は創作しない"
    ),
    "kenbun": "見聞コーナー。テーマ別の教養解説を放送する",
}

# Same replacement lib/radio_game_context.py applies to radio prompts.
PERSONA_REPLACE = (
    ("自分自身がソ連ゲームをプレイしているプレイヤーでもあります。",
     "ゲームの担当は現在のメイン画面に従います。"),
)

# Meaning: the Soviet game's score statistics, board snapshot and reply rules
# must not be presented as the state of the current game.
NON_SOVIET_STATE_SUFFIX = (
    "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません。"
    "現在の戦闘・勝敗・操作について、メモにない細部は推測で補わず、確認できる事実の範囲で自然に答えてください。"
)

# The prompt templates carry the Soviet game's rules in this slot by default. Keep this
# replacement to confirmed basic rules only; unmeasured screen details stay fail-closed.
HANJUKU_RULES_EN = (
    "【Current Game Rules (半熟英雄)】\n"
    "Hanjuku Hero is a Super Famicom realtime simulation RPG with monthly command phases, "
    "organized into 12 chapters. Send generals out to capture enemy castles and aim to defeat "
    "each chapter's boss. Chapter 12 is the last: its boss changes form (クーモン, スーモン, "
    "ボイルド), and defeating it for good plays the clear ending, which is the game clear. "
    "In battle, generals use normal attacks, eggs to summon egg monsters, and trump cards. During the monthly phase, spend funds on internal affairs such as "
    "reinforcements, purchases, and castle construction. Never explain it with the Soviet game's "
    "rules (countries, merging, score). Do not invent current screen details, unconfirmed wins "
    "or losses, or detailed mechanics missing from this memo; answer naturally within confirmed "
    "facts, and do not volunteer system-style uncertainty disclaimers when exact details were "
    "not requested."
)
HANJUKU_RULES_JA = (
    "\t【現在のゲームの基本ルール（半熟英雄）】\n"
    "\t- SFC版のリアルタイム＋月次コマンド制シミュレーションRPGで、全12話構成\n"
    "\t- 将軍を出撃させて敵城を制圧し、各話のボス撃破を目指す\n"
    "\t- 最終話は第12話。ボスはクーモン→スーモン→ボイルドと形を変え、倒し切るとクリアエンディングが流れて全話クリア（ゲームクリア）\n"
    "\t- 戦闘では通常攻撃のほか、たまご（エッグ）によるエッグモンスター召喚や切り札を使って戦う\n"
    "\t- 毎月の月次フェーズでは資金を使った補充・購入・築城などの内政を行う\n"
    "\t- ソ連ゲームの国・併合・得点のルールで説明しないこと。現在の画面詳細や未確認の勝敗、メモにない細かい仕様は推測で作らず、確認できる事実の範囲で自然に答えること。聞かれていないのに「確認できていません」と前置きしないこと"
)

HANJUKU_HOW_IT_WORKS = (
    "- 【半熟英雄BOTの仕組み】視聴者が半熟のBOTの動き方・AIの使い方（どう動いてるの、AIが操作してるの等）を聞いたときだけ、"
    "次の要点を噛み砕いて答える。このあとに並ぶソ連ゲームの戦略改善・メリケンAIの行は半熟BOTの話ではない",
    "  ・基本は人が決めたルール(ヒューリスティック)で動くBOT。画面を読み取り、決まった手順でボタンを押す",
    "  ・AIはBOTの動作ログを見て定期的に改善するために使う。いきなり大きく変えず、少しずつ直す保守的なやり方",
    "  ・難しい場面ではLLMがその場で判断する仕組みも組み込んだハイブリッド構成。ただしLLMが必要な場面は少ない",
    "  ・判断の理由は最終的にアルゴリズムへ置き換えられるので、この方針にしている",
    "  ・LLMがリアルタイムに判断するとレイテンシ(待ち時間)が問題になるため、いまはこの方式がベター",
)
HANJUKU_LLM_ON = "  ・いまの状態: LLMの動的判断は有効"
HANJUKU_LLM_OFF = "  ・いまの状態: LLMの動的判断は一時的に止めていて、ルールだけで動いている"

# The speedrun corner has its own rules memo (design §6).  Every sentence is a
# measured rule of the timer or the game flow; nothing about the screen layout
# is claimed.
SPEEDRUN_RULES_EN = (
    "【Current Game Rules (半熟英雄 スピードランチャレンジ)】\n"
    "This is a 12-chapter speedrun of 半熟英雄. Each chapter ends at the chapter-end save "
    "confirmation, and the run ends when the clear ending 「めでたし」 is read.\n"
    "PB is the fastest finished run. A segment best is the fastest measured time for one "
    "chapter (shown in gold), and Sum of Best is the sum of the 12 segment bests, a "
    "theoretical limit rather than an achieved time.\n"
    "Timer colors: yellow = segment best (a new PB on the total is also yellow), blue = not "
    "a segment best but faster than the same chapter in the PB, red = slower than the PB, "
    "white = equal to the PB or no comparison yet.\n"
    "A game over or a stalled screen ends the attempt, and the next corner starts a new run "
    "from the beginning. Timing precision depends on the observation interval (about 1 "
    "second), so times are not frame-accurate.\n"
    "Never explain this with the Soviet game's rules (countries, merging, score). Do not "
    "guess facts missing from this memo; answer naturally within confirmed facts, and do "
    "not volunteer system-style uncertainty disclaimers when exact details were not requested."
)
SPEEDRUN_RULES_JA = (
    "\t【現在のゲームの基本ルール（半熟英雄 スピードランチャレンジ）】\n"
    "\t- 全12話のタイムを競うスピードラン。各話の終わりの章末セーブ確認で区切り、最後は「めでたし」を読んだ時点で計測終了\n"
    "\t- PBは完走した試走のうち最速の合計タイム。区間ベストは1話ごとの最速タイム。Sum of Bestは12話の区間ベストを合計した理論値で、実際に出たタイムではない\n"
    "\t- 色の意味: 黄=区間ベスト更新(PB更新も黄)、青=区間ベストではないがPB時の区間より速い、赤=PB時の区間より遅い、白=PB時と同じか比較なし\n"
    "\t- ゲームオーバーや画面停滞でその試走は終わり、次回は最初から走り直す\n"
    "\t- 計測精度は観測間隔(約1秒)に依存する\n"
    "\t- ソ連ゲームの国・併合・得点のルールで説明しないこと。ルールを聞かれても、メモにないことは推測で作らず、確認できる事実の範囲で自然に答えること。聞かれていないのに「確認できていません」と前置きしないこと"
)
SPEEDRUN_OPS_LINE = (
    "- このコーナーは、BOTがクリアタイムを縮めるために改善を重ねていく計測コーナー"
)

# Same liveness bound as the overlay's ``speedrunTimerState``: a running timer
# whose heartbeat is older than this is not presented as current.
SPEEDRUN_STALE_MS = 30_000
SPEEDRUN_NO_INFO = "いまは半熟英雄 スピードランチャレンジのコーナー中。計測情報なし"
HANJUKU_GLOSSARY_SUFFIX = "メモにない細かい仕様は推測せず、分かる範囲で自然に答えること。"
_SPEEDRUN_VERDICTS = {
    "gold": "区間ベスト更新",
    "blue": "PB時の区間より速い",
    "red": "PB時の区間より遅い",
    "white": "PB時と同タイム",
}
_SPEEDRUN_DNF_REASONS = {
    "game_over": "ゲームオーバー",
    "stalled": "画面停滞",
    "stalemate": "戦況の膠着",
    "stopped": "運用停止",
}


REPO_GAMES_DIR = Path(__file__).resolve().parents[3] / "config" / "games"
REPO_HANJUKU_CONFIG = REPO_GAMES_DIR / "hanjuku-hero.toml"
REPO_SPEEDRUN_CONFIG = REPO_GAMES_DIR / "hanjuku-speedrun.toml"


def default_hanjuku_config() -> Path:
    """CLI default: the env override (tests), else this checkout's config. Callers that must not
    read ``os.environ`` (e.g. a provider with an allowlisted env) pass ``config=`` explicitly."""
    override = os.environ.get("DOCICH_HANJUKU_CONFIG_FILE")
    return Path(override) if override else REPO_HANJUKU_CONFIG


def default_speedrun_config() -> Path:
    """CLI default for the speedrun corner; the original corner keeps its own env key."""
    override = os.environ.get("DOCICH_HANJUKU_SPEEDRUN_CONFIG_FILE")
    return Path(override) if override else REPO_SPEEDRUN_CONFIG


def hanjuku_llm_enabled(path: Path | None = None) -> bool | None:
    """Measured from ``[hanjuku.chart_adjust]``; ``None`` when unreadable (never guess)."""
    import tomllib

    try:
        with (path or default_hanjuku_config()).open("rb") as stream:
            doc = tomllib.load(stream)
        cfg = (doc.get("hanjuku") or {}).get("chart_adjust") or {}
        enabled = cfg.get("enabled", False)
        agents = cfg.get("agents", "")
        if cfg.get("direct_enabled", False) is True:
            agents = cfg.get("direct_agents", "")
        if not isinstance(enabled, bool) or not isinstance(agents, str):
            return None
        return enabled and bool(agents.strip())
    except Exception:
        return None


def hanjuku_how_it_works(config: Path | None = None) -> list[str]:
    lines = list(HANJUKU_HOW_IT_WORKS)
    llm = hanjuku_llm_enabled(config)
    if llm is True:
        lines.append(HANJUKU_LLM_ON)
    elif llm is False:
        lines.append(HANJUKU_LLM_OFF)
    return lines


def non_soviet_game_state(game: str, blurb: str) -> str:
    return f"現在のメイン画面: {game} — {blurb}。" + NON_SOVIET_STATE_SUFFIX


CONFIG_GAME_INTRO_LIMIT = 240
#: Canonical maximum for the one-line corner summary exported in a profile.
#: Both consumers reject longer values instead of silently truncating a claim.
PROFILE_BLURB_LIMIT = 300


def configured_game_intro(game: str) -> str:
    """Return the bounded public ``[corner].intro`` configured for ``game``.

    Retro rotation games already carry one-sentence launch descriptions in
    ``config/games/*.toml``.  Those descriptions are the only generic rules
    fact used here: malformed TOML, missing intros, overlong text, control
    characters and template/shell metacharacters omit the intro rather than
    being sanitized into a different claim.
    """
    if not isinstance(game, str) or not _CONFIG_GAME_NAME_RE.fullmatch(game):
        return ""
    path = REPO_GAMES_DIR / f"{game}.toml"
    try:
        if path.is_symlink() or not path.is_file():
            return ""
        import tomllib

        with path.open("rb") as stream:
            doc = tomllib.load(stream)
    except Exception:
        return ""
    corner = doc.get("corner") if isinstance(doc, dict) else None
    intro = corner.get("intro") if isinstance(corner, dict) else None
    if not isinstance(intro, str):
        return ""
    text = intro.strip()
    if not text or len(text) > CONFIG_GAME_INTRO_LIMIT:
        return ""
    return text if _hanjuku_safe_text(text, CONFIG_GAME_INTRO_LIMIT) == text else ""


def configured_game_entry_exists(game: str) -> bool:
    """Whether ``game`` names any ``config/games`` entry, even an unreadable one."""
    if not isinstance(game, str) or not _CONFIG_GAME_NAME_RE.fullmatch(game):
        return False
    path = REPO_GAMES_DIR / f"{game}.toml"
    try:
        return path.exists() or path.is_symlink()
    except Exception:
        return False


#: Completed-match score logs that use the score as the game's public result.
#: Scenery/demo wrappers that write a zero placeholder are deliberately absent.
SCORE_PROFILE_GAMES = frozenset({
    "awkaster", "bastet", "connect4", "minesweeper", "moon-buggy",
    "ninvaders", "nsnake", "pacman4console", "pokete", "sokoban",
    "twenty48", "wumpus",
})
_SCORE_LOG_TAIL_BYTES = 64 * 1024
_SCORE_FACT_MAX_AGE_S = 24 * 60 * 60


def _score_age_text(age: float) -> str:
    if age < 60:
        return "1分未満前"
    if age < 3600:
        return f"{int(age // 60)}分前"
    return f"{int(age // 3600)}時間前"


def latest_completed_score_fact(game: str, state_dir: Path | None, *, clock=time.time) -> str:
    """Return the newest valid wrapper score as an explicitly completed result.

    The CLI wrappers append one JSON object per completed match.  Commentary
    must not confuse that receipt with the live board, so the fact names it as
    a completed score and carries its age.  The reader scans only a bounded
    tail backwards: a partially written final line or an A/B metadata row must
    not hide the preceding valid match, while malformed, future, stale or
    out-of-range rows never become prompt facts.
    """
    if game not in SCORE_PROFILE_GAMES or state_dir is None:
        return ""
    scores_dir = Path(state_dir) / "scores"
    path = scores_dir / f"{game}.jsonl"
    try:
        if stat.S_ISLNK(os.lstat(scores_dir).st_mode):
            return ""
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return ""
            if info.st_size > _SCORE_LOG_TAIL_BYTES:
                stream.seek(-_SCORE_LOG_TAIL_BYTES, os.SEEK_END)
            raw = stream.read(_SCORE_LOG_TAIL_BYTES + 1)
    except OSError:
        return ""
    now = float(clock())
    try:
        lines = raw.decode("utf-8", errors="strict").splitlines()
    except UnicodeDecodeError:
        return ""
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except (TypeError, ValueError):
            continue
        if not isinstance(row, dict) or row.get("game") != game or row.get("source") != "wrapper":
            continue
        score = row.get("score")
        ts = row.get("ts")
        if type(score) is not int or not 0 <= score <= 1_000_000_000:
            continue
        if type(ts) not in (int, float) or isinstance(ts, bool):
            continue
        age = now - float(ts)
        if not math.isfinite(age) or not 0 <= age <= _SCORE_FACT_MAX_AGE_S:
            continue
        return f"直近の完了スコアは{score}点（{_score_age_text(age)}）。"
    return ""


def generic_non_soviet_profile(game: str, intro: str, *, corner: bool = False,
                               measured_fact: str = "") -> dict:
    """Build the generic non-Soviet profile, with no invented facts when intro is empty."""
    subject = "コーナー" if corner else "ゲーム"
    english_noun = "corner" if corner else "game"
    english_title_noun = "Corner" if corner else "Game"
    description = intro or f"この{subject}の基本説明は現在確認できません。"
    intro_sentence = (
        description if description.endswith(("。", ".", "!", "?", "！", "？")) else description + "。"
    )
    game_state = (
        f"現在のメイン画面: {game} — {intro_sentence}"
        f"{measured_fact}"
        f"ソ連ゲームのスコア・盤面・ピース・建国統計はこの{subject}の状況ではありません。"
        "現在の画面状態・進行・結果・操作について、メモにない細部は推測で補わず、"
        "確認できる事実の範囲で自然に答えてください。"
    )
    ui_memo = (
        f"【現在のメイン画面（{game}）】{intro_sentence}"
        f"{measured_fact}"
        "細かい画面状態や勝敗はこのメモにないため、推測で補わないこと。"
    )
    rules_en = (
        f"【Current {english_title_noun} Rules ({game})】\n"
        f"This is a non-Soviet {english_noun} on the main screen. Use only the "
        "confirmed basic description and measured facts in the current game-state memo. Never explain it with the "
        "Soviet game's rules (countries, merging, score), and do not describe it as "
        "viewer-controlled unless that memo explicitly says so. Do not invent detailed controls, "
        "current screen facts, wins or losses; answer naturally within confirmed facts."
    )
    rules_ja = (
        f"\t【現在の{subject}の基本ルール（{game}）】\n"
        f"\t- {description}\n"
        "\t- ゲーム状態メモに明示がない限り、自動操作・視聴者チャット操作の有無を断定しないこと\n"
        "\t- ソ連ゲームの国・併合・得点のルールで説明しないこと。このメモにある基本説明を超える細かい操作方法・現在の画面状態・勝敗は推測で作らず、確認できる事実の範囲で自然に答えること"
    )
    profile = {
        "schema": SCHEMA,
        "game": game,
        "persona_replace": [list(pair) for pair in PERSONA_REPLACE],
        "game_state": game_state,
        "ui_memo": ui_memo,
        "game_rules": rules_en,
        "game_rules_ja": rules_ja,
        "ops_lines": [],
    }
    if intro:
        profile["blurb"] = intro
    return profile


def configured_game_profile(game: str, intro: str, state_dir: Path | None = None) -> dict:
    """Generic profile for a config-owned retro game plus bounded completed-score evidence."""
    return generic_non_soviet_profile(
        game, intro, measured_fact=latest_completed_score_fact(game, state_dir))


def doushi_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Return the same bounded ranking facts for game-state and chitchat UI memo."""
    fallback = non_soviet_game_state(DOUSHI_VIEW, DOUSHI_BLURB)
    if state_dir is None:
        return fallback, ""
    try:
        corner = json.loads((Path(state_dir) / "doushi_corner.json").read_text(encoding="utf-8"))
        identity = corner.get("doushi_runtime_identity") if isinstance(corner, dict) else None
        if not isinstance(identity, dict) or identity.get("game") != DOUSHI_VIEW:
            return fallback, ""
        runtime_id = identity.get("runtime_id")
        if not isinstance(runtime_id, str) or not runtime_id:
            return fallback, ""
        from ..naming import runtime_directory

        stored = json.loads(
            (runtime_directory(Path(state_dir), runtime_id) / "doushi_ranking.json").read_text(
                encoding="utf-8"))
    except Exception:
        return fallback, ""
    payload = stored.get("payload") if isinstance(stored, dict) else None
    if not isinstance(payload, dict):
        return fallback, ""

    def first_row(key: str) -> dict:
        rows = payload.get(key)
        return rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}

    def bounded(value, limit: int) -> str:
        return _bounded_public_text(value, limit)

    ranking_lines = []
    top_count = first_row("by_count")
    name = bounded(top_count.get("username"), 24)
    count = top_count.get("redemption_count")
    if name and type(count) is int and count >= 0:
        ranking_lines.append(f"排出枚数トップは同志{name}（{count}枚）。")
    top_points = first_row("by_points")
    spender = bounded(top_points.get("username"), 24)
    points = top_points.get("total_points")
    if spender and type(points) is int and points >= 0:
        ranking_lines.append(f"使用ポイントトップは同志{spender}（{points}ポイント）。")
    top_card = first_row("popular_cards")
    card = bounded(top_card.get("card_name"), 24)
    drawn = top_card.get("actual_count")
    if card and type(drawn) is int and drawn >= 0:
        ranking_lines.append(f"人気カードは{card}（{drawn}枚）。")
    if not ranking_lines:
        return fallback, ""

    intro = "- いまは同志カード大賞のコーナー中です。同志カードの成績ランキングを発表しています。"
    game_state = "".join([intro, *ranking_lines, "画面に無い数字は創作しないこと。"])[:600]
    ui_memo = ("【同志カード大賞の実測ランキング】" + "".join(ranking_lines)
               + "このメモにない順位や数値は補わないこと。")[:300]
    return game_state, ui_memo


def doushi_game_state(state_dir: Path | None) -> str:
    """Return the bounded game-state projection used by the native provider."""
    return doushi_profile_context(state_dir)[0]


def _read_json_bounded(path: Path, limit: int):
    """Read one bounded regular JSON file; never mutate or quarantine it."""
    try:
        meta = os.lstat(path)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > limit:
            return None
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


_PROFILE_BAD_CHARS = set("$`\\<>\x7f")


def _bounded_public_text(value: object, limit: int) -> str:
    """Bound public payload text before it enters either prompt implementation.

    Ranking names come from Twitch and case/suspect text comes from generated
    JSON.  The shell profile applies these strings through prompt slots that
    must not acquire shell/template metacharacters or control characters merely
    because a public payload contained them.  Whitespace is flattened because
    several consumers assemble the facts as one sentence.
    """
    if not isinstance(value, str):
        return ""
    flattened = " ".join(value.split())
    cleaned = "".join(
        ch for ch in flattened
        if ch >= " " and ch not in _PROFILE_BAD_CHARS
    )
    return cleaned[:limit]


def mystery_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded airing mystery facts for game-state and chitchat UI memo."""
    fallback = non_soviet_game_state(MYSTERY_VIEW, VIEW_PROFILE_BLURBS[MYSTERY_VIEW])
    if state_dir is None:
        return fallback, ""
    payload = _read_json_bounded(Path(state_dir) / "mystery_view.json", 64 * 1024)
    case = payload.get("case") if isinstance(payload, dict) else None
    if not isinstance(case, dict):
        return fallback, ""

    phase = _bounded_public_text(payload.get("phase"), 24)
    victim = _bounded_public_text(case.get("victim"), 40)
    place = _bounded_public_text(case.get("place"), 40)
    rows = case.get("suspects") if isinstance(case.get("suspects"), list) else []
    names = []
    for row in rows[:5]:
        if not isinstance(row, dict):
            continue
        name = _bounded_public_text(row.get("name"), 24)
        role = _bounded_public_text(row.get("role"), 16)
        if name:
            names.append(f"{name}（{role}）" if role else name)
    if not (victim or place or names):
        return fallback, ""

    event = ""
    if victim or place:
        event = f"事件: {victim or '被害者不明'}が{place or '場所未明'}で巻き込まれた事件。"
    suspects = "容疑者: " + "、".join(names) + "。" if names else ""
    label = MYSTERY_PHASE_LABELS.get(phase)
    phase_text = f"いまの段階: {label}。" if label else ""
    caution = "画面に無い設定や真相は創作しないこと。"
    game_state = (
        "- いまはAI探偵ミステリーのコーナー中です。"
        + event + suspects + phase_text
        + "視聴者はアンケートで尋問先や犯人を投票します。" + caution
    )[:600]
    ui_label = "容疑者（一部）: " if len(names) > 2 else "容疑者: "
    ui_suspects = ui_label + "、".join(names[:2]) + "。" if names else ""
    ui_memo = (
        "【AI探偵ミステリーの事件】"
        + event + ui_suspects + phase_text + caution
    )[:300]
    return game_state, ui_memo


def yosou_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded airing prediction facts for game-state and chitchat UI memo."""
    fallback = non_soviet_game_state(YOSOU_VIEW, VIEW_PROFILE_BLURBS[YOSOU_VIEW])
    if state_dir is None:
        return fallback, ""
    try:
        from .. import prediction_leaderboard as leaderboard

        ledger_path = Path(state_dir) / leaderboard.FILE
        # The shared loader intentionally treats a missing ledger as an empty
        # one for board views. Comment replies must distinguish "not
        # initialized" from a real initialized ledger with zero settled rounds.
        if ledger_path.is_symlink() or not ledger_path.is_file():
            return fallback, ""
        ledger = leaderboard.load(ledger_path)
        boards = leaderboard.boards(ledger)
        counts = leaderboard.stats(ledger)
    except Exception:
        return fallback, ""
    rows = boards.get("hit_rate") if isinstance(boards, dict) else None
    rows = rows if isinstance(rows, list) else []
    count_text = f"確定した予想は{counts.get('rounds') or 0}件。"
    top_text = ""
    if rows:
        top = rows[0] if isinstance(rows[0], dict) else {}
        name = _bounded_public_text(top.get("user_name") or top.get("user_login"), 24)
        if name:
            rounds = top.get("rounds") if type(top.get("rounds")) is int else 0
            hits = top.get("hits") if type(top.get("hits")) is int else 0
            top_text = f"的中率トップは同志{name}（{rounds}回中{hits}回）。"
    caution = "画面に無い数字や順位は創作しないこと。"
    # Keep each fact on its own line in the game-state slot: downstream context
    # sanitization is line-oriented, so a display name must not share the
    # count's line.  The chitchat memo is intentionally one compact sentence.
    game_state = "\n".join([
        "- いまは予想王のコーナー中です。チャンネルポイント予想の結果を発表しています。",
        count_text,
        *([top_text] if top_text else []),
        caution,
    ])[:600]
    ui_memo = ("【予想王の実測ランキング】" + count_text + top_text + caution)[:300]
    return game_state, ui_memo


def _active_runtime_identity(game: str, state_dir: Path | None) -> dict | None:
    """The canonical active runtime for ``game``, or None when unconfirmed."""
    if state_dir is None:
        return None
    switch = _read_json_bounded(Path(state_dir) / "game_switch.json", 256 * 1024)
    active = switch.get("active") if isinstance(switch, dict) else None
    if (not isinstance(switch, dict) or switch.get("phase") not in {"ready", "draining"}
            or not isinstance(active, dict) or active.get("game") != game):
        return None
    if not isinstance(active.get("runtime_id"), str) or not active["runtime_id"]:
        return None
    if type(active.get("generation")) is not int or active["generation"] < 1:
        return None
    if not isinstance(active.get("lease_id"), str) or not active["lease_id"]:
        return None
    return active


def _same_runtime_identity(value: object, active: dict) -> bool:
    """Exact owner/runtime match for the four GameSwitch identity fields."""
    if not isinstance(value, dict):
        return False
    return all(value.get(key) == active.get(key)
               for key in ("game", "runtime_id", "generation", "lease_id"))


def weather_profile_context(state_dir: Path | None, *, clock=None) -> tuple[str, str]:
    """Bounded airing weather facts for game-state and chitchat UI memo.

    The snapshot itself is already validated against the JMA publication clock,
    while the cue file is accepted only when its owner identity is exactly the
    active GameSwitch runtime.  That pair prevents a previous round or a
    hand-written local file from becoming commentary about the current map.
    """
    blurb = VIEW_PROFILE_BLURBS[WEATHER_VIEW]
    fallback = non_soviet_game_state(WEATHER_VIEW, blurb)
    active = _active_runtime_identity(WEATHER_VIEW, state_dir)
    if active is None:
        return fallback, ""
    clock = time.time if clock is None else clock
    try:
        from ..weather_view import read_presentation_cue, read_view

        root = Path(state_dir)
        view = read_view(root / "weather" / "snapshot.json", clock=clock)
        cue = read_presentation_cue(
            root / "weather_corner.json",
            runtime_id=active["runtime_id"],
            generation=active["generation"],
            lease_id=active["lease_id"],
        )
    except Exception:
        return fallback, ""

    date_text = _bounded_public_text(view.get("date"), 16)
    date_fact = ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text):
        year, month, day = date_text.split("-")
        date_fact = f"予報日: {int(month)}月{int(day)}日。"
    if not date_fact:
        return fallback, ""

    status = cue.get("status")
    item_index = cue.get("item_index")
    cities = view.get("cities") if isinstance(view.get("cities"), list) else []
    focus = ""
    if status in {"failed", "stopped"}:
        focus = "音声を再生できないため、無音で全国地図を表示中。"
    elif type(item_index) is int and 1 <= item_index <= len(cities):
        item = cities[item_index - 1]
        city = _bounded_public_text(item.get("city"), 16)
        weather = _bounded_public_text(item.get("weather"), 80)
        high = item.get("high_c") if type(item.get("high_c")) is int else None
        low = item.get("low_c") if type(item.get("low_c")) is int else None
        temperatures = []
        if high is not None:
            temperatures.append(f"最高{high}度")
        if low is not None:
            temperatures.append(f"最低{low}度")
        temperature_text = f"気温は{'、'.join(temperatures)}。" if temperatures else ""
        if city and weather:
            focus = f"現在の地点: {city}。天気: {weather}。{temperature_text}"
    elif item_index == 0:
        focus = "現在は全国予報の導入を読み上げ中。"
    elif item_index == 12:
        focus = "現在は全国予報のまとめを表示中。"
    if not focus:
        return fallback, ""

    caution = "メモに無い地域の詳細・警報・被害・服装の助言は創作しないこと。"
    facts = [date_fact, focus]
    state_suffix = (
        "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
        + caution
    )
    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {WEATHER_VIEW} — {intro}", facts, state_suffix, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在の天気予報】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


def jiji_news_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded current-slide facts for the airing jiji-news briefing.

    The payload is shared only by the exact owner runtime recorded in
    ``jiji_news_corner.json``.  Internal verification sources are deliberately
    not copied into prompts; only the same public slide fields the view renders
    are surfaced, bounded and without publisher/URL details.
    """
    blurb = VIEW_PROFILE_BLURBS[JIJI_NEWS_VIEW]
    fallback = non_soviet_game_state(JIJI_NEWS_VIEW, blurb)
    active = _active_runtime_identity(JIJI_NEWS_VIEW, state_dir)
    if active is None:
        return fallback, ""
    try:
        from ..jiji_news_corner import (
            BRIEFING_DIRNAME, PAYLOAD_FILENAME, RUNTIME_IDENTITY_KEY, STATE_FILENAME,
        )
        from ..jiji_news_view import PROGRESS_FILENAME, load_payload, load_progress

        root = Path(state_dir)
        owner = _read_json_bounded(root / STATE_FILENAME, 64 * 1024)
        if (not isinstance(owner, dict) or owner.get("status") != "active"
                or not _same_runtime_identity(owner.get(RUNTIME_IDENTITY_KEY), active)):
            return fallback, ""
        payload_path = root / BRIEFING_DIRNAME / PAYLOAD_FILENAME
        payload = load_payload(payload_path)
        slides = payload.get("slides") if isinstance(payload.get("slides"), list) else []
        if not slides:
            return fallback, ""
        progress = load_progress(payload_path.with_name(PROGRESS_FILENAME))
        index = payload.get("active_slide_index")
        if (isinstance(progress, dict)
                and type(progress.get("active_slide_index")) is int
                and 0 <= progress["active_slide_index"] < len(slides)):
            index = progress["active_slide_index"]
        if type(index) is not int or not 0 <= index < len(slides):
            return fallback, ""
        slide = slides[index]
    except Exception:
        return fallback, ""

    badge = _bounded_public_text(slide.get("badge"), 32)
    title = _bounded_public_text(slide.get("title"), 96)
    topic = _bounded_public_text(slide.get("topic"), 120)
    highlight = _bounded_public_text(slide.get("highlight"), 160)
    if not (badge and title):
        return fallback, ""

    facts = [f"{index + 1}/{len(slides)}枚目のスライド: {badge}「{title}」。"]
    if topic:
        facts.append(f"テーマ: {topic}。")
    if highlight:
        facts.append(f"要点: {highlight}。")
    caution = "出典URL・媒体名・未表示のスライド内容・他のニュースは創作しないこと。"
    state_suffix = (
        "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
        + caution
    )
    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {JIJI_NEWS_VIEW} — {intro}", facts, state_suffix, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在の時事ニュース】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


_MARKET_PAPER_MARKETS = {
    STOCK_PAPER_VIEW: "stocks",
    FX_PAPER_VIEW: "fx",
}
_MARKET_PAPER_CLOSE_REASONS = {
    "session_end": "時間切れ",
    "risk_stop": "損失限度",
    "stop_loss": "損切り",
    "trailing_stop": "トレーリングストップ",
    "take_profit": "利確",
    "max_hold": "保有時間上限",
    "signal_reverse": "逆方向シグナル",
}
_MARKET_SYMBOL_RE = re.compile(r"[A-Z0-9_]{3,20}")


def _market_money_text(value: object) -> str:
    """Compact signed yen text for validated numeric strings."""
    try:
        from decimal import Decimal, ROUND_HALF_UP

        amount = Decimal(str(value))
    except Exception:
        return ""
    if not amount.is_finite():
        return ""
    rounded = amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if rounded == 0:
        return "0円"
    sign = "+" if rounded > 0 else "-"
    return f"{sign}{abs(rounded)}円"


def _latest_market_metric(db_path: Path) -> dict | None:
    """Read the newest committed paper-trading metric without creating state.

    The worker owns the SQLite writer.  Commentary may only observe committed
    rows, so this opens the fixed database read-only; a missing/corrupt file is
    simply absent evidence rather than a reason to create or repair production
    trading state from the prompt path.
    """
    try:
        if (stat.S_ISLNK(os.lstat(db_path.parent.parent).st_mode)
                or stat.S_ISLNK(os.lstat(db_path.parent).st_mode)
                or stat.S_ISLNK(os.lstat(db_path).st_mode)):
            return None
        connection = sqlite3.connect(
            f"file:{db_path}?mode=ro", uri=True, timeout=0.2)
        try:
            row = connection.execute(
                "SELECT body FROM metrics ORDER BY ts DESC LIMIT 1").fetchone()
            fills = connection.execute(
                "SELECT body FROM fills ORDER BY ts DESC LIMIT 12").fetchall()
            try:
                report_row = connection.execute(
                    "SELECT body FROM reports ORDER BY rowid DESC LIMIT 1").fetchone()
            except sqlite3.Error:
                report_row = None
        finally:
            connection.close()
        if row is None:
            return None
        metric = json.loads(row[0])
        if not isinstance(metric, dict):
            return None
        close_fill = None
        for fill_row in fills:
            fill = json.loads(fill_row[0])
            if isinstance(fill, dict) and fill.get("kind") == "close":
                close_fill = fill
                break
        report = None
        if report_row is not None:
            candidate = json.loads(report_row[0])
            if isinstance(candidate, dict):
                report = candidate
        return {"metric": metric, "close_fill": close_fill, "report": report}
    except Exception:
        return None


def market_paper_profile_context(game: str, state_dir: Path | None, *, clock=None) -> tuple[str, str]:
    """Bounded current paper-trading facts for stock/FX result corners.

    The account database is intentionally persistent across individual airing
    runtimes: unlike generated-corner payloads, the paper account is the long
    lived object the broadcast is reporting.  The active GameSwitch identity
    still gates exposure, and only already-committed numeric metrics plus the
    latest public close reason are copied into the prompt.  Raw quotes, feed
    provenance, policy identifiers and audit metadata stay out of commentary.
    """
    blurb = VIEW_PROFILE_BLURBS[game]
    fallback = non_soviet_game_state(game, blurb)
    market = _MARKET_PAPER_MARKETS.get(game)
    if market is None:
        return fallback, ""
    active = _active_runtime_identity(game, state_dir)
    if active is None:
        return fallback, ""
    clock = time.time if clock is None else clock
    db_path = Path(state_dir) / "market-paper" / market / "paper.sqlite3"
    latest = _latest_market_metric(db_path)
    if latest is None:
        return fallback, ""
    metric = latest["metric"]
    try:
        as_of = float(metric.get("as_of"))
    except (TypeError, ValueError):
        return fallback, ""
    now = clock()
    if not math.isfinite(as_of) or as_of > now + 5 or now - as_of > 90:
        return fallback, ""

    positions = metric.get("positions") if isinstance(metric.get("positions"), dict) else {}
    # Account limits cap positions well below this; a larger object is corrupt
    # persistent state, not evidence that should reach commentary.
    if len(positions) > 20:
        return fallback, ""
    symbols = [symbol for symbol in sorted(positions)[:3]
               if isinstance(symbol, str) and _MARKET_SYMBOL_RE.fullmatch(symbol)]
    realized = _market_money_text(metric.get("realized_jpy"))
    unrealized = _market_money_text(metric.get("unrealized_jpy"))
    equity = _market_money_text(metric.get("equity_jpy"))
    if not (realized and unrealized and equity):
        return fallback, ""

    holding = f"保有は{len(positions)}件"
    if symbols:
        holding += "（" + "、".join(symbols) + "）"
    facts = [
        f"評価資産は{equity}。",
        f"確定損益は{realized}、含み損益は{unrealized}。",
        holding + "。",
    ]
    try:
        market_as_of = float(metric.get("market_as_of"))
    except (TypeError, ValueError):
        market_as_of = 0.0
    if not math.isfinite(market_as_of) or now - market_as_of > 20:
        facts.append("価格入力は確認中で、表示値は最新でない可能性がある。")
    if market == "stocks":
        selector = _read_json_bounded(
            Path(state_dir) / "market-paper" / market / "selector-state.json", 64 * 1024)
        focused = selector.get("focused_symbols") if isinstance(selector, dict) else None
        try:
            selector_as_of = float(selector.get("as_of")) if isinstance(selector, dict) else 0.0
        except (TypeError, ValueError):
            selector_as_of = 0.0
        if (isinstance(focused, list) and math.isfinite(selector_as_of)
                and 0 <= now - selector_as_of <= 90):
            focused_symbols = [symbol for symbol in focused[:4]
                               if isinstance(symbol, str) and _MARKET_SYMBOL_RE.fullmatch(symbol)]
            if focused_symbols:
                facts.append("注目銘柄: " + "、".join(focused_symbols) + "。")
    report = latest.get("report")
    if isinstance(report, dict) and report.get("complete") in (True, False):
        period_pnl = _market_money_text(report.get("period_pnl_jpy"))
        if period_pnl:
            certainty = "確定" if report["complete"] is True else "暫定"
            facts.append(f"直近発表の期間損益は{period_pnl}（{certainty}）。")
    close_fill = latest.get("close_fill")
    if isinstance(close_fill, dict):
        symbol = close_fill.get("symbol")
        pnl = _market_money_text(close_fill.get("net_pnl_jpy"))
        reason = close_fill.get("reason")
        if (isinstance(symbol, str) and _MARKET_SYMBOL_RE.fullmatch(symbol)
                and pnl and isinstance(reason, str)):
            reason_text = _MARKET_PAPER_CLOSE_REASONS.get(reason, "条件不明")
            facts.append(f"直近の決済: {symbol}、{reason_text}で{pnl}。")
    caution = "価格予測・投資助言・メモに無い売買理由は創作しないこと。"
    state_suffix = (
        "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
        + caution
    )
    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {game} — {intro}", facts, state_suffix, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在のペーパートレード】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


def lawsim_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded current-frame facts for the airing law simulator.

    The session payload is transient under the exact active runtime directory.
    Only the frame currently selectable by the view is surfaced; future votes
    and the final outcome stay out of the prompt until they are actually on
    screen, so the comment AI cannot spoil the fixed scenario.
    """
    blurb = VIEW_PROFILE_BLURBS[LAWSIM_VIEW]
    fallback = non_soviet_game_state(LAWSIM_VIEW, blurb)
    active = _active_runtime_identity(LAWSIM_VIEW, state_dir)
    if active is None:
        return fallback, ""
    try:
        from ..lawsim_view import PROGRESS_FILENAME, load_payload, load_progress
        from ..naming import runtime_directory

        root = Path(state_dir)
        runtimes = root / "runtimes"
        runtime_dir = runtime_directory(root, active["runtime_id"])
        if (stat.S_ISLNK(os.lstat(runtimes).st_mode)
                or stat.S_ISLNK(os.lstat(runtime_dir).st_mode)):
            return fallback, ""
        payload_path = runtime_dir / "lawsim_session.json"
        payload = load_payload(payload_path)
        frames = payload.get("frames") if isinstance(payload.get("frames"), list) else []
        if not frames:
            return fallback, ""
        progress = load_progress(payload_path.with_name(PROGRESS_FILENAME))
        if (not isinstance(progress, dict)
                or type(progress.get("frame_index")) is not int
                or not 0 <= progress["frame_index"] < len(frames)):
            return fallback, ""
        index = progress["frame_index"]
        frame = frames[index]
    except Exception:
        return fallback, ""

    title = _bounded_public_text(payload.get("title"), 96)
    republic = _bounded_public_text(payload.get("republic"), 80)
    heading = _bounded_public_text(frame.get("heading"), 96)
    text = _bounded_public_text(frame.get("text"), 180)
    telop = _bounded_public_text(frame.get("telop"), 160)
    if not (title and heading):
        return fallback, ""

    scene = f"{index + 1}/{len(frames)}枚目の場面: {heading}。"
    detail = telop or text
    facts = [f"会議: 「{title}」（{republic}）。" if republic else f"会議: 「{title}」。", scene]
    if detail:
        facts.append(f"内容: {detail}。")
    caution = "未来の審議・最終結果・メモに無い法律効果は創作しないこと。"
    state_suffix = (
        "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
        + caution
    )
    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {LAWSIM_VIEW} — {intro}", facts, state_suffix, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在の法律シミュレーター】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


def _read_othello_projection(state_dir: Path, active: dict) -> dict | None:
    """Read the active view-written projection without prompt-time network I/O.

    The view process owns remote polling and writes the spectator-safe payload
    into its exact runtime directory after every successful poll.  Commentary
    consumes only that fresh transient receipt.  A stopped view or remote
    control outage makes the timestamp stale, so the profile falls back instead
    of describing an old board as live.
    """
    try:
        from ..naming import runtime_directory
        from ..othello_view import PROJECTION_STATE_FILENAME

        root = Path(state_dir)
        runtimes = root / "runtimes"
        runtime_dir = runtime_directory(root, active["runtime_id"])
        path = runtime_dir / PROJECTION_STATE_FILENAME
        if (stat.S_ISLNK(os.lstat(runtimes).st_mode)
                or stat.S_ISLNK(os.lstat(runtime_dir).st_mode)
                or stat.S_ISLNK(os.lstat(path).st_mode)):
            return None
        state = _read_json_bounded(path, 32 * 1024)
        if not isinstance(state, dict) or state.get("schema_version") != 1:
            return None
        written_at = state.get("written_at")
        if type(written_at) not in (int, float) or isinstance(written_at, bool):
            return None
        age = time.time() - float(written_at)
        if not math.isfinite(age) or not 0 <= age <= 5.0:
            return None
        projection = state.get("projection")
        if not isinstance(projection, dict):
            return None
        if (projection.get("runtime_id") != active.get("runtime_id")
                or projection.get("generation") != active.get("generation")
                or projection.get("lease_id") != active.get("lease_id")):
            return None
        return projection
    except Exception:
        return None


def othello_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded live othello facts for game-state and chitchat UI memo."""
    blurb = VIEW_PROFILE_BLURBS[OTHELLO_VIEW]
    fallback = non_soviet_game_state(OTHELLO_VIEW, blurb)
    active = _active_runtime_identity(OTHELLO_VIEW, state_dir)
    if active is None or state_dir is None:
        return fallback, ""
    data = _read_othello_projection(Path(state_dir), active)
    if data is None:
        return fallback, ""

    try:
        from ..othello_view import OUTCOME_LABELS, PHASE_LABELS

        phase = data.get("phase")
        phase_label = PHASE_LABELS.get(phase)
        if phase_label is None:
            return fallback, ""
        facts = [f"状態は{phase_label}。"]
        scores = data.get("scores")
        black = scores.get("black") if isinstance(scores, dict) else None
        white = scores.get("white") if isinstance(scores, dict) else None
        if (type(black) is int and type(white) is int
                and 0 <= black <= 64 and 0 <= white <= 64):
            facts.append(f"石数は黒{black}−白{white}。")
        moves = data.get("movesPlayed")
        if type(moves) is int and 0 <= moves <= 64:
            facts.append(f"手数は{moves}。")
        turn = data.get("turn")
        if phase == "PLAYING" and turn in {"black", "white"}:
            facts.append("手番は視聴者（黒）。" if turn == "black" else "手番はAI（白）。")
        outcome = data.get("outcome")
        outcome_label = OUTCOME_LABELS.get(outcome)
        if outcome_label:
            facts.append(f"勝敗は{outcome_label}。")
            result = data.get("result")
            result_black = result.get("black") if isinstance(result, dict) else None
            result_white = result.get("white") if isinstance(result, dict) else None
            if (type(result_black) is int and type(result_white) is int
                    and 0 <= result_black <= 64 and 0 <= result_white <= 64):
                facts.append(f"最終石数は黒{result_black}−白{result_white}。")
    except Exception:
        return fallback, ""

    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    caution = "画面に無い着手・読み筋・未来の結果は創作しないこと。"
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {OTHELLO_VIEW} — {intro}", facts, caution, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在のオセロ】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


def new_corner_profile_context(game: str, state_dir: Path | None) -> tuple[str, str]:
    """Bounded airing topic and current-frame facts for generated study corners.

    The payload is regenerated for every runtime and removed with that
    runtime.  Accept it only while ``game_switch.json`` names the same view
    and runtime identity; otherwise the generic corner profile remains the
    fail-closed answer rather than reusing a previous topic.  The manager's
    active-frame pointer is likewise accepted only through the same freshness
    and range validation as the browser view, so a stopped worker cannot make
    old generated text look like the current screen.
    """
    blurb = VIEW_PROFILE_BLURBS.get(game, "")
    fallback = non_soviet_game_state(game, blurb)
    if state_dir is None:
        return fallback, ""
    try:
        from ..naming import runtime_directory
        from ..new_corner_runtime import CORNER_SPECS, progress_frames, render_overlay
        from ..new_corner_view import ACTIVE_FRAME_FILENAME, read_active_frame

        corner_id = game.removesuffix("-view")
        if corner_id not in CORNER_SPECS or f"{corner_id}-view" != game:
            return fallback, ""
        root = Path(state_dir)
        switch = _read_json_bounded(root / "game_switch.json", 256 * 1024)
        active = switch.get("active") if isinstance(switch, dict) else None
        if not isinstance(active, dict) or active.get("game") != game:
            return fallback, ""
        runtime_id = active.get("runtime_id")
        if not isinstance(runtime_id, str) or not runtime_id:
            return fallback, ""
        runtimes = root / "runtimes"
        runtime_dir = runtime_directory(root, runtime_id)
        if (stat.S_ISLNK(os.lstat(runtimes).st_mode)
                or stat.S_ISLNK(os.lstat(runtime_dir).st_mode)):
            return fallback, ""

        runtime_state = _read_json_bounded(runtime_dir / "new_corner_runtime.json", 16 * 1024)
        if not isinstance(runtime_state, dict):
            return fallback, ""
        identity_keys = ("game", "runtime_id", "generation", "lease_id")
        if (any(runtime_state.get(key) != active.get(key) for key in identity_keys)
                or runtime_state.get("corner") != corner_id
                or runtime_state.get("status") not in {"prepared", "active"}):
            return fallback, ""

        stored = _read_json_bounded(runtime_dir / "new_corner_record.json", 256 * 1024)
        if not isinstance(stored, dict) or stored.get("corner") != corner_id:
            return fallback, ""
        record = stored.get("record")
        if not isinstance(record, dict) or record.get("corner") != corner_id:
            return fallback, ""
        overlay = render_overlay(record, corner_id)
        frames = progress_frames(record, corner_id)
    except Exception:
        return fallback, ""

    frame_facts = []
    # ``read_active_frame`` is the view's own bounded validator.  Reusing it
    # keeps comment generation aligned with the browser instead of inventing a
    # second freshness/range contract for the same transient pointer.
    active_frame = read_active_frame(runtime_dir / ACTIVE_FRAME_FILENAME, len(frames))
    if active_frame is not None:
        frame = frames[active_frame["index"]]
        index = frame.get("index")
        total = frame.get("total")
        kind = frame.get("kind")
        if (type(index) is int and type(total) is int
                and total == len(frames) and 0 <= index < total):
            if kind == "start":
                label = "開始"
            elif kind == "end":
                label = "終了"
            else:
                label = _bounded_public_text(frame.get("label"), 40)
            if label:
                frame_facts.append(f"現在のframe: {index + 1}/{total}枚目（{label}）。")
            if kind == "section":
                heading = _bounded_public_text(frame.get("heading"), 96)
                text = _bounded_public_text(frame.get("text"), 150)
                if heading:
                    frame_facts.append(f"見出し: {heading}。")
                if text:
                    frame_facts.append(f"内容: {text}。")

    title = _bounded_public_text(overlay.get("title"), 96)
    summary = _bounded_public_text(overlay.get("summary"), 220)
    byline = _bounded_public_text(overlay.get("paperByline"), 160)
    if not (title or summary or byline):
        return fallback, ""

    intro = blurb if blurb.endswith(("。", ".", "!", "?", "！", "？")) else blurb + "。"
    topic = f"放送テーマ: {title}。" if title else ""
    outline = f"冒頭概要: {summary}。" if summary else ""
    paper = f"論文情報: {byline}。" if byline else ""
    caution = "このメモに無い細部・出典本文・未来のframe内容は創作しないこと。"
    # The active frame is more useful to chitchat than the long opening
    # summary: within the fixed memo budget, trailing optional facts are the
    # first ones dropped.  Keep the current screen evidence ahead of background.
    facts = [fact for fact in (topic, *frame_facts, outline, paper) if fact]
    state_suffix = (
        "ソ連ゲームのスコア・盤面・ピース・建国統計はこのコーナーの状況ではありません。"
        + caution
    )
    game_state = _facts_with_required_suffix(
        f"現在のメイン画面: {game} — {intro}", facts, state_suffix, 600)
    ui_memo = _facts_with_required_suffix(
        "【現在の解説テーマ】", facts, caution, 300)
    if not game_state or not ui_memo:
        return fallback, ""
    return game_state, ui_memo


def watch_streak_profile_context(state_dir: Path | None) -> tuple[str, str]:
    """Bounded airing watch-streak facts for game-state and chitchat UI memo."""
    fallback = non_soviet_game_state(WATCH_STREAK_VIEW, VIEW_PROFILE_BLURBS[WATCH_STREAK_VIEW])
    if state_dir is None:
        return fallback, ""
    try:
        from .. import watch_streak_leaderboard as leaderboard

        ledger = leaderboard.load(Path(state_dir) / leaderboard.FILE)
        rows = leaderboard.ranking(ledger, limit=3)
        counts = leaderboard.stats(ledger)
    except Exception:
        return fallback, ""
    count_text = f"記録済みの視聴者は{counts.get('viewers') or 0}名。"
    ranking_lines = []
    for row in rows:
        name = _bounded_public_text(row.get("user_name"), 24)
        streak = row.get("streak") if type(row.get("streak")) is int else 0
        if name:
            ranking_lines.append(f"{row.get('rank')}位は同志{name}（{streak}連続視聴）。")
    caution = "画面に無い数字や順位は創作しないこと。"
    game_state = "\n".join([
        "- いまは連続視聴ランキングのコーナー中です。Twitchの視聴記録を集計しています。",
        count_text,
        *ranking_lines,
        caution,
    ])[:600]
    ui_memo = (
        "【連続視聴ランキングの実測値】" + count_text + "".join(ranking_lines) + caution
    )[:300]
    return game_state, ui_memo


def _non_negative_int(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _hms(milliseconds: int) -> str:
    total = max(0, int(milliseconds)) // 1000
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}"


def _signed_short(milliseconds: int) -> str:
    sign = "+" if milliseconds >= 0 else "−"
    total = abs(int(milliseconds)) // 1000
    minutes, seconds = divmod(total, 60)
    return f"{sign}{minutes}:{seconds:02d}"


def _last_speedrun_split(splits, segment_count: int):
    """The newest fully measured split, or ``None`` (a bad row is never guessed)."""
    if not isinstance(splits, list):
        return None
    for item in reversed(splits):
        if not isinstance(item, dict):
            continue
        index = _non_negative_int(item.get("index"))
        end_index = _non_negative_int(item.get("end_index"))
        segment = _non_negative_int(item.get("segment_ms"))
        cumulative = _non_negative_int(item.get("cumulative_ms"))
        verdict = item.get("verdict")
        if index is None or end_index is None or segment is None or cumulative is None:
            continue
        if index >= segment_count or end_index >= segment_count or end_index < index:
            continue
        if verdict not in _SPEEDRUN_VERDICTS:
            continue
        delta = item.get("delta_ms")
        if type(delta) is not int:
            delta = None
        return index, end_index, segment, cumulative, verdict, delta
    return None


def speedrun_state(state_dir: Path | None, now: float | None = None) -> str:
    """Measured speedrun facts only, bounded to 300 characters.

    The timer is shown only while ``game_switch.json`` names this game and the
    same runtime.  A missing, corrupt, stale (running heartbeat over 30s), or
    mismatched timer returns ``計測情報なし`` with no numbers at all.  The RTA
    package is imported only on this path; the ``hanjuku-hero`` profile never
    touches it.
    """
    if state_dir is None:
        return SPEEDRUN_NO_INFO
    state_dir = Path(state_dir)
    now_ms = int((time.time() if now is None else now) * 1000)

    switch = _read_json_bounded(state_dir / "game_switch.json", 256 * 1024)
    active = switch.get("active") if isinstance(switch, dict) else None
    if not isinstance(active, dict) or active.get("game") != SPEEDRUN:
        return SPEEDRUN_NO_INFO
    active_runtime = active.get("runtime_id")
    if not isinstance(active_runtime, str) or not active_runtime:
        return SPEEDRUN_NO_INFO

    try:
        from ..hanjuku_speedrun.rta import store, timer as rta_timer
    except Exception:
        return SPEEDRUN_NO_INFO

    data_dir = state_dir.joinpath(*store.DATA_PARTS)
    raw = _read_json_bounded(data_dir / store.TIMER_FILE, store.MAX_TIMER_BYTES)
    if not isinstance(raw, dict):
        return SPEEDRUN_NO_INFO
    if raw.get("schema") != rta_timer.SCHEMA or raw.get("game") != rta_timer.GAME:
        return SPEEDRUN_NO_INFO
    status = raw.get("status")
    if status not in rta_timer.STATUSES:
        return SPEEDRUN_NO_INFO
    runtime_id = raw.get("runtime_id")
    if not isinstance(runtime_id, str) or runtime_id != active_runtime:
        return SPEEDRUN_NO_INFO

    started = _non_negative_int(raw.get("started_at_ms"))
    ended = _non_negative_int(raw.get("ended_at_ms"))
    if status != "pending" and started is None:
        return SPEEDRUN_NO_INFO
    if status in ("finished", "dnf") and ended is None:
        return SPEEDRUN_NO_INFO
    heartbeat = _non_negative_int(raw.get("heartbeat_at_ms"))
    if status == "running" and (heartbeat is None
                                or now_ms - heartbeat > SPEEDRUN_STALE_MS):
        return SPEEDRUN_NO_INFO
    current = raw.get("current_index", 0)
    if type(current) is not int or not 0 <= current <= rta_timer.SEGMENT_COUNT:
        return SPEEDRUN_NO_INFO
    if status in ("pending", "running") and current >= rta_timer.SEGMENT_COUNT:
        return SPEEDRUN_NO_INFO

    comparison = raw.get("comparison") if isinstance(raw.get("comparison"), dict) else {}
    records = None
    records_raw = _read_json_bounded(data_dir / store.RECORDS_FILE, store.MAX_RECORDS_BYTES)
    if isinstance(records_raw, dict) and records_raw.get("game") in (None, rta_timer.GAME):
        try:
            records = rta_timer.normalize_records(records_raw)
        except Exception:
            records = None

    pb_total = None
    pb_cumulative = None
    sum_of_best = None
    pb_known = False
    if records is not None:
        pb_known = True
        pb = records.get("pb") if isinstance(records.get("pb"), dict) else None
        if pb is not None:
            pb_total = _non_negative_int(pb.get("total_ms"))
            values = pb.get("cumulative_ms")
            pb_cumulative = values if isinstance(values, list) else None
        sum_of_best = _non_negative_int(records.get("sum_of_best_ms"))
    else:
        if "pb_total_ms" in comparison:
            pb_known = True
            pb_total = _non_negative_int(comparison.get("pb_total_ms"))
        values = comparison.get("pb_cumulative_ms")
        pb_cumulative = values if isinstance(values, list) else None
        sum_of_best = _non_negative_int(comparison.get("sum_of_best_ms"))

    parts = ["いまは半熟英雄 スピードランチャレンジのコーナー中。"]
    attempt_no = _non_negative_int(raw.get("attempt_no"))
    attempt = f"第{attempt_no}試走" if attempt_no else "試走"
    if status == "pending":
        parts.append(f"{attempt}の開始前。")
    elif status == "running":
        parts.append(
            f"{attempt}、第{current + 1}話を走行中、経過 {_hms(now_ms - (started or 0))}。")
    elif status == "finished":
        elapsed = (ended or 0) - (started or 0)
        if raw.get("pb_updated") is True:
            parts.append(f"{attempt}は完走してPB更新、記録 {_hms(elapsed)}。")
        elif raw.get("total_verdict") == "red":
            parts.append(f"{attempt}は完走したがPBより遅い、記録 {_hms(elapsed)}。")
        else:
            parts.append(f"{attempt}は完走、記録 {_hms(elapsed)}。")
    else:
        reason = _SPEEDRUN_DNF_REASONS.get(raw.get("dnf_reason"))
        elapsed = _hms((ended or 0) - (started or 0))
        parts.append(f"{attempt}は{reason}で打ち切り、経過 {elapsed}。" if reason
                     else f"{attempt}は打ち切り、経過 {elapsed}。")

    if pb_total is not None:
        parts.append(f"PB {_hms(pb_total)}。")
    elif pb_known:
        parts.append("PBはまだ無い。")

    last = _last_speedrun_split(raw.get("splits"), rta_timer.SEGMENT_COUNT)
    if last is not None:
        index, end_index, segment, cumulative, verdict, delta = last
        chapter = (f"第{index + 1}話" if index == end_index
                   else f"第{index + 1}〜{end_index + 1}話")
        if pb_cumulative is not None and end_index < len(pb_cumulative):
            pb_cum = _non_negative_int(pb_cumulative[end_index])
            if pb_cum is not None:
                parts.append(f"{chapter}終了時点でPB比 "
                             f"{_signed_short(cumulative - pb_cum)}。")
        detail = f"直前の{chapter}は {_hms(segment)}、"
        if verdict == "white" and delta is None:
            detail += "比較なし"
        else:
            detail += _SPEEDRUN_VERDICTS[verdict]
        if delta is not None:
            detail += f"（PB比 {_signed_short(delta)}）"
        parts.append(detail + "。")

    if sum_of_best is not None:
        parts.append(f"Sum of Best {_hms(sum_of_best)}。")

    output = ""
    for part in parts:
        if len(output) + len(part) > 300:
            break
        output += part
    return output or SPEEDRUN_NO_INFO


HANJUKU_STALE_SEC = 30
#: A clear stays the news until the corner hands over.
HANJUKU_CLEARED_SEC = 600
HANJUKU_EVENT_WINDOW_SEC = 90
HANJUKU_DECISIONS_MAX_BYTES = 5 * 1024 * 1024
HANJUKU_DECISIONS_TAIL_BYTES = 128 * 1024
_HANJUKU_RUNTIME_RE = re.compile(r"g([1-9][0-9]*)-([a-f0-9]{6,32})")
_HANJUKU_MONTH_RE = re.compile(r"([1-9][0-9]{0,3})-([1-9]|1[0-2])")
_HANJUKU_SCREEN_RE = re.compile(r"[A-Za-z0-9_]{1,40}")
_HANJUKU_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029$`\\<>]")
_HANJUKU_BATTLE_SCREENS = frozenset({
    "battle", "battle_menu", "battle_menu_pending",
    "egg_battle_menu", "egg_battle_menu_pending",
    "monster_menu", "monster_menu_pending",
    "egg_choice_menu", "okunote_menu", "card_select",
    "attack_started", "defense_started", "boss_attack_started",
    "field_encounter_started",
})
_HANJUKU_SCREEN_PHASES = {
    "month_menu": "月次コマンド画面。",
    "month_sub": "月次コマンド画面。",
    "castle_menu": "出撃・城コマンド準備画面。",
    "general_list": "出撃・城コマンド準備画面。",
    "card_select": "出撃・城コマンド準備画面。",
    "sortie_confirm": "出撃・城コマンド準備画面。",
    "map_target": "出撃・城コマンド準備画面。",
    "field": "マップ画面。",
    "map": "マップ画面。",
}


def _hanjuku_safe_text(value, limit: int) -> str:
    """One printable bounded string; template/shell metacharacters are removed."""
    if not isinstance(value, str):
        return ""
    return _HANJUKU_UNSAFE_RE.sub("", value).strip()[:limit]


def _hanjuku_int(value, lo: int, hi: int) -> int | None:
    return value if type(value) is int and lo <= value <= hi else None


def _join_fact_parts(parts: list[str], limit: int) -> str:
    """Join whole measured sentences only; never cut one in the middle."""
    output = ""
    for part in parts:
        if len(output) + len(part) > limit:
            break
        output += part
    return output


def _facts_with_required_suffix(prefix: str, facts: list[str], suffix: str, limit: int) -> str:
    """Fit whole facts and the mandatory safety suffix, dropping trailing facts."""
    for count in range(len(facts), 0, -1):
        output = _join_fact_parts([prefix, *facts[:count], suffix], limit)
        if output.endswith(suffix):
            return output
    return ""


def _hanjuku_battle_fact(battle, screen_kind: str) -> str:
    if not isinstance(battle, dict) or screen_kind not in _HANJUKU_BATTLE_SCREENS:
        return ""
    ally = _hanjuku_safe_text(battle.get("ally"), 16)
    enemy = _hanjuku_safe_text(battle.get("enemy"), 16)
    if not (ally and enemy):
        return ""
    ally_hp = _hanjuku_int(battle.get("ally_hp"), 0, 9999)
    enemy_hp = _hanjuku_int(battle.get("enemy_hp"), 0, 9999)
    left = f"味方「{ally}」" + (f"(HP{ally_hp})" if ally_hp is not None else "")
    right = f"敵「{enemy}」" + (f"(HP{enemy_hp})" if enemy_hp is not None else "")
    return f"{left}と{right}が戦闘中。"


def _hanjuku_monster_fact(policy: dict, screen_kind: str) -> str:
    panel = policy.get("monster_panel")
    if not isinstance(panel, dict) or screen_kind != "monster_menu":
        return ""
    ally = _hanjuku_safe_text(panel.get("ally"), 16)
    enemy = _hanjuku_safe_text(panel.get("enemy"), 16)
    if not (ally or enemy):
        return ""
    ally_hp = _hanjuku_int(panel.get("ally_hp"), 0, 9999)
    enemy_hp = _hanjuku_int(panel.get("enemy_hp"), 0, 9999)
    sides = []
    if ally:
        sides.append(f"味方「{ally}」" + (f"(HP{ally_hp})" if ally_hp is not None else ""))
    if enemy:
        sides.append(f"敵「{enemy}」" + (f"(HP{enemy_hp})" if enemy_hp is not None else ""))
    fact = "召喚獣戦: " + " 対 ".join(sides) + "。"
    choice = policy.get("monster_menu_choice")
    label = ""
    if choice == "retreat":
        label = "たまごにもどれ"
    elif choice in {"skill1", "skill2"}:
        rows = policy.get("monster_menu_key")
        skills = []
        if isinstance(rows, list):
            for row in rows:
                name = _hanjuku_safe_text(row, 16)
                if name and "もどれ" not in name:
                    skills.append(name)
        index = 0 if choice == "skill1" else 1
        if len(skills) > index:
            label = skills[index]
    if label:
        fact += f"選択中の技: {label}。"
    else:
        fact += "召喚獣コマンドを表示中。"
    return fact


def _hanjuku_measured_facts(policy: dict, bot: dict) -> tuple[list[str], bool]:
    """Project measured facts; core facts lead so bounded trimming never drops them first."""
    facts: list[str] = []
    core_fact = False
    raw_screen = bot.get("screen_kind")
    screen_kind = (raw_screen if isinstance(raw_screen, str)
                   and _HANJUKU_SCREEN_RE.fullmatch(raw_screen) else "")

    chapter = _hanjuku_int(policy.get("chapter"), 1, 12)
    if chapter is not None:
        core_fact = True
        facts.append(f"第{chapter}話。")
    month = policy.get("month")
    month_match = _HANJUKU_MONTH_RE.fullmatch(month) if isinstance(month, str) else None
    if month_match:
        facts.append(f"{int(month_match[1])}年{int(month_match[2])}月。")

    monster = _hanjuku_monster_fact(policy, screen_kind)
    battle = _hanjuku_battle_fact(policy.get("battle"), screen_kind)
    if monster:
        core_fact = True
        facts.append(monster)
    if battle:
        core_fact = True
        facts.append(battle)

    gold = _hanjuku_int(policy.get("gold"), 0, 1000000)
    if gold is not None:
        facts.append(f"資金{gold}G。")
    captured = policy.get("captured")
    if isinstance(captured, list):
        names = [_hanjuku_safe_text(item, 12) for item in captured[:3]]
        names = [name for name in names if name]
        fact = f"制圧{len(captured)}城"
        if names:
            fact += "（" + "、".join(names) + "）"
        facts.append(fact + "。")

    if screen_kind and not battle and not monster:
        phase = _HANJUKU_SCREEN_PHASES.get(screen_kind)
        if phase:
            facts.append(phase)

    stats = policy.get("stats")
    if isinstance(stats, dict):
        wins = _hanjuku_int(stats.get("wins"), 0, 1000000)
        losses = _hanjuku_int(stats.get("losses"), 0, 1000000)
        if wins is not None and losses is not None:
            facts.append(f"判定済み{wins}勝{losses}敗。")
    return facts, core_fact


def _hanjuku_finale_fact(found: dict) -> str:
    """What a reply must know once the final boss is down (hanjuku_finale)."""
    form = _hanjuku_safe_text(found.get("form"), 16)
    if found["stage"] == "cleared":
        return ("最終話（第12話）のボスを倒し、クリアエンディングに到達。全話クリア（ゲームクリア）でこの挑戦は終わった。"
                "まだ攻略中・ボス戦中とは言わず、クリアを喜び、祝福や感想に応じること。")
    if found["stage"] == "ending":
        return ("いまはクリアエンディングの最中。最終話（第12話）のボスはもう倒し終え、全話クリア（ゲームクリア）。"
                "まだボス戦中・これからボスとは言わず、クリアを喜び、祝福や感想に応じること。")
    if found.get("won"):
        return (f"最終話（第12話）のボス「{form}」に勝った直後で、いまは戦闘画面でも地図画面でもない。"
                "ボスは形を変えて続くことがあり、このままクリアエンディングへ進むこともある。"
                "まだボス戦中とも、クリア確定とも言い切らず、勝ったことを喜ぶこと。"
                "視聴者がエンディングやクリアを祝っているときは否定せず一緒に喜ぶこと。")
    return (f"最終話（第12話）のボス「{form}」との戦いのあと、しばらく戦闘画面でも地図画面でもない。"
            "勝敗とエンディングかどうかは未確認なので、まだボス戦中とも勝ったとも言い切らないこと。"
            "視聴者がエンディングやクリアを祝っているときは否定せず一緒に喜ぶこと。")


def _hanjuku_terminal_fact(run: dict) -> str:
    reason = run.get("terminal_reason")
    candidate = bool(run.get("terminal_candidate"))
    if reason == "game_over" or (not reason and candidate):
        return "直前にゲームオーバー（タイトル画面へ復帰）。"
    if reason == "screen_stalled":
        return "直前に画面停滞を検出して今回の挑戦が終了。"
    if reason == "input_stalled":
        return "直前に入力停滞を検出して今回の挑戦が終了。"
    if reason == "battle_stalemate":
        return "直前に戦況が長時間動かず、今回の挑戦を打ち切って終了。"
    return ""


def _read_hanjuku_decision_rows(path: Path):
    """Recent complete decision rows; ``None`` means the log itself is unsafe."""
    try:
        meta = os.lstat(path)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    if not stat.S_ISREG(meta.st_mode) or meta.st_size > HANJUKU_DECISIONS_MAX_BYTES:
        return None
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            offset = max(0, stream.tell() - HANJUKU_DECISIONS_TAIL_BYTES)
            stream.seek(offset)
            tail = stream.read()
    except OSError:
        return None
    newline_terminated = tail.endswith(b"\n")
    if offset:
        tail = tail.partition(b"\n")[2]
    lines = tail.splitlines()
    if lines and not newline_terminated:
        # append_log writes one JSON object plus '\n' atomically. A final
        # unterminated line is still being appended; only newline-terminated
        # corrupt rows make the log unsafe.
        lines = lines[:-1]
    rows = []
    for raw in lines:
        try:
            row = json.loads(raw)
        except (ValueError, UnicodeError):
            return None
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _hanjuku_decision_event_sentence(row: dict) -> str:
    kind = row.get("decision")
    ally = _hanjuku_safe_text(row.get("ally"), 16)
    enemy = _hanjuku_safe_text(row.get("enemy"), 16)
    castle = _hanjuku_safe_text(row.get("castle"), 16)
    if kind == "battle_result" and ally and enemy and row.get("outcome") in {"win", "loss"}:
        result = "勝利" if row.get("outcome") == "win" else "敗北"
        return f"直前の戦闘: 味方「{ally}」が敵「{enemy}」に{result}。"
    if kind == "battle_start" and ally and enemy:
        return f"直前の戦闘開始: 味方「{ally}」対敵「{enemy}」。"
    if kind == "defense_observed" and castle:
        return f"直前に{castle}城が攻め込まれた。"
    if kind == "castle_lost_observed" and castle:
        return f"直前に{castle}城を喪失。"
    if kind == "castle_owned_observed" and castle:
        return f"直前に{castle}城を確保。"
    card = _hanjuku_safe_text(row.get("card"), 16)
    if kind == "battle_egg_dropped" and enemy and card:
        return f"直前の戦闘: 敵「{enemy}」が「{card}」で卵を落とした。"
    return ""


def _hanjuku_recent_event_facts(runtime_dir: Path, active: dict, now_sec: float):
    rows = []
    # append_log rotates the active file into .previous before opening a new
    # active file. Read both tails so events just before rotation remain
    # available inside the short recent-event window.
    for name in ("hanjuku_decisions.previous.jsonl", "hanjuku_decisions.jsonl"):
        part = _read_hanjuku_decision_rows(runtime_dir / name)
        if part is None:
            return None
        rows.extend(part)
    kinds = {"battle_result", "battle_start", "defense_observed",
             "castle_lost_observed", "castle_owned_observed", "battle_egg_dropped"}
    candidates = []
    for row in rows:
        if row.get("event") != "decision" or row.get("decision") not in kinds:
            continue
        if any(row.get(key) != active.get(key)
               for key in ("game", "runtime_id", "generation", "lease_id")):
            continue
        at = row.get("at")
        if (type(at) not in (int, float) or isinstance(at, bool)
                or not math.isfinite(at) or not 0 <= now_sec - at <= HANJUKU_EVENT_WINDOW_SEC):
            continue
        candidates.append(row)
    candidates.sort(key=lambda row: row.get("at"), reverse=True)
    facts = []
    battle_results = set()
    for row in candidates:
        pair = (_hanjuku_safe_text(row.get("ally"), 16),
                _hanjuku_safe_text(row.get("enemy"), 16))
        if row.get("decision") == "battle_start" and pair in battle_results:
            continue
        sentence = _hanjuku_decision_event_sentence(row)
        if not sentence or sentence in facts:
            continue
        if row.get("decision") == "battle_result":
            battle_results.add(pair)
        facts.append(sentence)
        if len(facts) == 2:
            break
    return facts


def _valid_hanjuku_active(active) -> bool:
    if not isinstance(active, dict) or active.get("game") != HANJUKU:
        return False
    runtime_id = active.get("runtime_id")
    if not isinstance(runtime_id, str):
        return False
    match = _HANJUKU_RUNTIME_RE.fullmatch(runtime_id)
    generation = active.get("generation")
    return bool(match and type(generation) is int and int(match[1]) == generation
                and isinstance(active.get("lease_id"), str) and active.get("lease_id"))


def _safe_hanjuku_glossary(comments_text: str, *, state_names=()) -> str:
    """Glossary extraction is prompt enrichment only; never break the profile."""
    try:
        return hanjuku_glossary.build_memo(comments_text, state_names=state_names)
    except Exception:
        return ""


def _inject_hanjuku_state_glossary(text: str, glossary_memo: str) -> str:
    """Insert a glossary before the mandatory non-Soviet safety suffix."""
    if not glossary_memo:
        return text
    suffix = NON_SOVIET_STATE_SUFFIX
    base = text[:-len(suffix)] if text.endswith(suffix) else text
    return _join_fact_parts([base, glossary_memo, suffix], 1200)


def _hanjuku_glossary_ui_memo(glossary_memo: str) -> str:
    """Standalone UI memo for glossary-only/fallback cases, safety suffix last."""
    if not glossary_memo:
        return ""
    return _join_fact_parts([glossary_memo, HANJUKU_GLOSSARY_SUFFIX], 700)


def hanjuku_profile_context(state_dir: Path | None, *, now: float | None = None,
                             comments_text: str = "") -> tuple[str, str]:
    """Measured original-Hanjuku state for game-state and chitchat UI memo.

    The read path is fail-closed: a missing, stale, cross-game, cross-runtime,
    nonterminal stopped, or symlinked state returns the long-standing static
    fallback, with no runtime number or name carried over. A fresh terminal
    state is measured evidence and is kept in the memo. ``comments_text`` may
    still add static reference facts for explicitly mentioned monsters/cards.
    """
    base_glossary = _safe_hanjuku_glossary(comments_text)
    fallback = _inject_hanjuku_state_glossary(
        non_soviet_game_state(HANJUKU, HANJUKU_BLURB), base_glossary)
    empty = (fallback, _hanjuku_glossary_ui_memo(base_glossary))
    if state_dir is None:
        return empty
    try:
        root = Path(state_dir)
        switch_path = root / "game_switch.json"
        switch = _read_json_bounded(switch_path, 256 * 1024)
        if not isinstance(switch, dict) or switch.get("phase") != "ready":
            return empty
        active = switch.get("active")
        if not _valid_hanjuku_active(active):
            return empty
        runtime_id = active["runtime_id"]
        runtimes = root / "runtimes"
        runtime_dir = runtimes / runtime_id
        try:
            if (stat.S_ISLNK(os.lstat(runtimes).st_mode)
                    or stat.S_ISLNK(os.lstat(runtime_dir).st_mode)):
                return empty
        except OSError:
            return empty
        run = _read_json_bounded(runtime_dir / "hanjuku_run.json", 256 * 1024)
        bot_path = runtime_dir / "hanjuku_bot.json"
        bot = _read_json_bounded(bot_path, 256 * 1024)
        if not isinstance(run, dict) or not isinstance(bot, dict):
            return empty
        keys = ("game", "runtime_id", "generation", "lease_id")
        trace = bot.get("decision_trace")
        if (any(type(run.get(key)) is not type(active.get(key))
                or run.get(key) != active.get(key) for key in keys)
                or not isinstance(trace, dict)
                or any(type(trace.get(key)) is not type(active.get(key))
                       or trace.get(key) != active.get(key) for key in keys)):
            return empty
        now_sec = time.time() if now is None else now
        policy = bot.get("policy")
        policy = policy if isinstance(policy, dict) else {}
        finale = hanjuku_finale.stage(runtime_dir, run, policy.get("chapter"), now_sec)
        # The run state alone proves these two; the bot may be idle by then.
        ended = finale is not None and finale["stage"] in {"ending", "cleared"}
        terminal_fact = "" if finale else _hanjuku_terminal_fact(run)
        if run.get("playing") is not True and not terminal_fact and not ended:
            return empty
        observed = run.get("observed_at")
        limit = (HANJUKU_CLEARED_SEC if finale and finale["stage"] == "cleared"
                 else HANJUKU_STALE_SEC)
        if (type(observed) not in (int, float) or isinstance(observed, bool)
                or not math.isfinite(observed) or not 0 <= now_sec - observed <= limit):
            return empty
        try:
            bot_mtime = os.lstat(bot_path).st_mtime
        except OSError:
            return empty
        if not ended and not 0 <= now_sec - bot_mtime <= HANJUKU_STALE_SEC:
            return empty
        latest = _read_json_bounded(switch_path, 256 * 1024)
        if (not isinstance(latest, dict) or latest.get("phase") != "ready"
                or latest.get("active") != active):
            return empty

        if finale:
            # Chapter, HP and "last battle" would read as the boss phase.
            facts, core_fact, event_facts = [_hanjuku_finale_fact(finale)], True, []
        else:
            facts, core_fact = _hanjuku_measured_facts(policy, bot)
            event_facts = _hanjuku_recent_event_facts(runtime_dir, active, now_sec)
        if event_facts is None:
            return empty
        facts = [terminal_fact, *event_facts, *facts] if terminal_fact else [*event_facts, *facts]
        if terminal_fact or event_facts:
            core_fact = True
        if not facts or not core_fact:
            return empty
        glossary_memo = _safe_hanjuku_glossary(
            comments_text, state_names=() if finale else hanjuku_glossary.state_panel_names(policy))
        if glossary_memo:
            facts.append(glossary_memo)

        prefix = f"現在のメイン画面: {HANJUKU} — {HANJUKU_BLURB}。"
        suffix = ("ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません。"
                  "このメモにない細かい画面表示や未確認の勝敗・理由は推測で作らず、"
                  "確認できる事実の範囲で自然に答えること。聞かれていないのに"
                  "「確認できていません」と前置きしないでください。")
        game_state = _facts_with_required_suffix(prefix, facts, suffix, 1200)
        if not game_state:
            return empty

        ui_suffix = ("ゲームと無関係な話題には無理にゲームを混ぜないが、対象を明示しない驚き・感嘆の短いリアクション"
                     "（例:『えー』『うわ』『まじか』『おお』等）は、直近の画面状況や終局イベントへの反応として"
                     "自然に受け止めてよい。ゲームの話題・質問・ツッコミやその短い反応のときだけ"
                     "この実測状況を使って答え、メモにない細かい数値・勝敗は作らず、"
                     "確認できる事実の範囲で自然に答えること。"
                     "聞かれていないのに「確認できていません」と前置きしないこと。")
        ui_memo = _facts_with_required_suffix(
            "【現在のメイン画面（半熟英雄の実測状況）】", facts, ui_suffix, 700)
        if not ui_memo:
            return empty
        return game_state, ui_memo
    except Exception:
        return empty


def build(game: str, *, config: Path | None = None, state_dir: Path | None = None,
          now: float | None = None, comments_text: str = "") -> dict | None:
    """Return the replacement profile for ``game``; ``None`` when docich has none.

    ``state_dir`` is the docich state directory (holding ``game_switch.json``
    and ``trading/status.json``). PAPER, Doushi, the public ranking/mystery
    views and the speedrun profile read it; the original Hanjuku profile also
    reads it fail-closed for measured runtime facts.
    """
    if game == PAPER:
        profile = paper_corner_profile.build(state_dir, now=now)
        profile["blurb"] = paper_corner_profile.BLURB
        profile["persona_replace"] = [list(pair) for pair in PERSONA_REPLACE]
        return profile
    if game == TSUITATE_VIEW:
        profile = tsuitate_corner_profile.build(state_dir)
        profile["blurb"] = tsuitate_corner_profile.BLURB
        profile["persona_replace"] = [list(pair) for pair in PERSONA_REPLACE]
        return profile
    if game == TRPG_VIEW:
        profile = trpg_corner_profile.build(state_dir, now=now)
        profile["blurb"] = TRPG_BLURB
        profile["persona_replace"] = [list(pair) for pair in PERSONA_REPLACE]
        return profile
    if game == DOUSHI_VIEW:
        game_state, ui_memo = doushi_profile_context(state_dir)
        return {
            "schema": SCHEMA,
            "game": game,
            "persona_replace": [list(pair) for pair in PERSONA_REPLACE],
            "game_state": game_state,
            "ui_memo": ui_memo,
            "game_rules": DOUSHI_RULES_EN,
            "game_rules_ja": DOUSHI_RULES_JA,
            "ops_lines": [],
            "blurb": DOUSHI_BLURB,
        }
    if game == TOIRE_GO:
        return {
            "schema": SCHEMA,
            "game": game,
            "persona_replace": [list(pair) for pair in PERSONA_REPLACE],
            "game_state": TOIRE_GO_GAME_STATE,
            "ui_memo": TOIRE_GO_UI_MEMO,
            "game_rules": TOIRE_GO_RULES_EN,
            "game_rules_ja": TOIRE_GO_RULES_JA,
            "ops_lines": list(TOIRE_GO_OPS_LINES),
            "blurb": TOIRE_GO_BLURB,
        }
    if game == SPEEDRUN:
        if config is None:
            config = default_speedrun_config()
        ops_lines = hanjuku_how_it_works(config)
        # The shared explanation comes first; this line says what the corner is.
        ops_lines.insert(1, SPEEDRUN_OPS_LINE)
        speedrun_game_state = speedrun_state(state_dir, now=now)
        speedrun_glossary = _safe_hanjuku_glossary(comments_text)
        speedrun_ui_memo = ""
        if speedrun_glossary:
            speedrun_game_state = _join_fact_parts(
                [speedrun_game_state, speedrun_glossary, HANJUKU_GLOSSARY_SUFFIX], 1200)
            speedrun_ui_memo = _hanjuku_glossary_ui_memo(speedrun_glossary)
        return {
            "schema": SCHEMA,
            "game": game,
            "persona_replace": [list(pair) for pair in PERSONA_REPLACE],
            "game_state": speedrun_game_state,
            # The Soviet UI memo (graph/status windows, Meriken AI) is not this screen.
            "ui_memo": speedrun_ui_memo,
            "game_rules": SPEEDRUN_RULES_EN,
            "game_rules_ja": SPEEDRUN_RULES_JA,
            "ops_lines": ops_lines,
            "blurb": SPEEDRUN_BLURB,
        }
    if game == HANJUKU:
        game_state, ui_memo = hanjuku_profile_context(
            state_dir, now=now, comments_text=comments_text)
        return {
            "schema": SCHEMA,
            "game": game,
            "persona_replace": [list(pair) for pair in PERSONA_REPLACE],
            "game_state": game_state,
            "ui_memo": ui_memo,
            "game_rules": HANJUKU_RULES_EN,
            "game_rules_ja": HANJUKU_RULES_JA,
            "ops_lines": hanjuku_how_it_works(config),
            "blurb": HANJUKU_BLURB,
        }
    if game in ("sorengame", "soren91"):
        return None
    dynamic_view_state = {
        MYSTERY_VIEW: mystery_profile_context,
        YOSOU_VIEW: yosou_profile_context,
        WATCH_STREAK_VIEW: watch_streak_profile_context,
    }.get(game)
    if dynamic_view_state is not None:
        profile = generic_non_soviet_profile(game, VIEW_PROFILE_BLURBS[game], corner=True)
        # The shell and native consumers share this launcher projection.  Use
        # the measured public payload when present, with the dynamic helper's
        # own fail-closed static fallback when it is absent or malformed.  Keep
        # the generic UI memo on fallback so chitchat still knows which corner
        # owns the screen; replace it only with measured facts.
        game_state, ui_memo = dynamic_view_state(state_dir)
        profile["game_state"] = game_state
        if ui_memo:
            profile["ui_memo"] = ui_memo
        return profile
    view_blurb = VIEW_PROFILE_BLURBS.get(game)
    if view_blurb is not None:
        profile = generic_non_soviet_profile(game, view_blurb, corner=True)
        if game == WEATHER_VIEW:
            dynamic_state, dynamic_ui_memo = weather_profile_context(state_dir)
        elif game == JIJI_NEWS_VIEW:
            dynamic_state, dynamic_ui_memo = jiji_news_profile_context(state_dir)
        elif game == LAWSIM_VIEW:
            dynamic_state, dynamic_ui_memo = lawsim_profile_context(state_dir)
        elif game in _MARKET_PAPER_MARKETS:
            dynamic_state, dynamic_ui_memo = market_paper_profile_context(game, state_dir)
        elif game == OTHELLO_VIEW:
            dynamic_state, dynamic_ui_memo = othello_profile_context(state_dir)
        else:
            dynamic_state, dynamic_ui_memo = new_corner_profile_context(game, state_dir)
        if dynamic_ui_memo:
            # Only a validated payload for the exact active runtime replaces
            # the static corner explanation; every missing/mismatched file
            # keeps the generic fail-closed profile above.
            profile["game_state"] = dynamic_state
            profile["ui_memo"] = dynamic_ui_memo
        return profile
    if not configured_game_entry_exists(game):
        return None
    # A malformed or unreadable config still proves that the active screen is a
    # configured non-Soviet game. Omit the unconfirmed intro but keep the
    # minimal non-Soviet profile; returning None here would let the caller fall
    # back to the Soviet state/rules, which is precisely the unsafe failure mode.
    return configured_game_profile(game, configured_game_intro(game), state_dir)


def default_state_dir() -> Path:
    """Resolve the docich state directory for the launcher.

    Prefer the operator's explicit state directory, then the canonical switch
    file's directory (the layout Soren's comment worker already uses), then the
    shared resolver's checkout/VM defaults.  Never invent a path from the game
    name.
    """
    configured = (os.environ.get("DOCICH_STATE_DIR") or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else Path.cwd() / path
    canonical = (os.environ.get("DOCICH_GAME_SWITCH_CANONICAL_FILE") or "").strip()
    if canonical:
        path = Path(canonical).expanduser()
        return (path if path.is_absolute() else Path.cwd() / path).parent
    from docich.soren_corner_stats import resolve_state_dir

    return resolve_state_dir()


MAX_COMMENTS_FILE_BYTES = 64 * 1024


def read_comments_file(path: str | None) -> str:
    """Read a bounded UTF-8 comments file fail-open; invalid input is empty."""
    if not isinstance(path, str) or not path:
        return ""
    try:
        file_path = Path(path).expanduser()
        meta = os.lstat(file_path)
        if not stat.S_ISREG(meta.st_mode):
            return ""
        with file_path.open("rb") as stream:
            data = stream.read(MAX_COMMENTS_FILE_BYTES + 1)
        return data[:MAX_COMMENTS_FILE_BYTES].decode("utf-8", errors="ignore")
    except Exception:
        return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docich-comment-profile")
    parser.add_argument("game")
    parser.add_argument("--comments-file", default=None,
                        help="optional UTF-8 comment batch used for Hanjuku glossary extraction")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    profile = build(args.game, state_dir=default_state_dir(),
                    comments_text=read_comments_file(args.comments_file))
    if profile is not None:  # an unsupported game prints nothing: the shell keeps its own prompt
        sys.stdout.write(json.dumps(profile, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
