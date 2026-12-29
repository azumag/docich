"""Bounded viewer-title facts; never publish free-form runtime or handoff text.

The output vocabulary is reviewed code. Runtime input contributes validated
counts only. No strategy code is imported or executed to describe a stream.

The wording follows the channel's canonical persona
(``src/docich/comment/prompts/comment_persona_main.md``): a Soviet-loving AI
that plays the game itself, first person 「私」, with one short piece of wit and
no preaching. ``soren91`` is the one game whose on-screen personality is the
American AI (``comment_persona_soren91.md``), so its title keeps 「僕」 instead
of putting the main persona's voice on top of a different character.
Facts stay exact: a cleared chapter, a durable record and the next goal are
never merged, and no phrase claims an unobserved result.  Each phrase is kept
inside the 40-character strategy budget and the 100-character cross-platform
title budget.
"""
from __future__ import annotations

import json
import math
import time
import os
import stat
from pathlib import Path

from .hanjuku_family import ORIGINAL, SPEEDRUN


def _text(path: Path, limit: int = 65536) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError('invalid title evidence')
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('oversized title evidence')
    return data.decode('utf-8')


def _json(path: Path) -> dict:
    value = json.loads(_text(path))
    if not isinstance(value, dict):
        raise ValueError('invalid title evidence')
    return value



def _variant(game: str, state_dir: Path, choices: tuple[str, ...]) -> str:
    try:
        state = _json(state_dir / 'game_switch.json')
        active = state.get('active')
        generation = active.get('generation') if isinstance(active, dict) else None
        if (isinstance(active, dict) and state.get('phase') == 'ready' and active.get('game') == game
                and type(generation) is int and 0 < generation < 10**12):
            return choices[generation % len(choices)]
    except (OSError, ValueError, UnicodeError, RecursionError):
        pass
    return choices[0]

# Describe the game's objective in the on-screen persona's voice, never an
# unobserved success or improvement.  The wit stays to one short aside so the
# title still reads as the current game and goal.
CHALLENGES = {
    ORIGINAL: '私が将軍と卵で城を攻略。次はどの城に赤い旗を立てるか',
    SPEEDRUN: '半熟英雄を最速で走り切る。私の計測に無駄な一秒はない',
    'sorengame': '私の合体計画、小さな国からソ連へ。建国は私の手で',
    'soren91': '僕の合体計画、落とす場所は計算済み。建国まで一直線',
    'nethack': '私が迷宮を探索。罠も空腹も、ソ連式の粘りで突破する',
    'bastet': '不利なブロックでも挑戦。私の計画に無駄な一手はない',
    'gnurobots': '私のロボットがマップを探索。障害物は西側より素直だ',
    'moon-buggy': '月面の穴を飛び越える。私の走り、西側の月面車より上手い',
    'ninvaders': '迫る敵を撃退する。私の狙撃、同志諸君も見ていて',
    'nsnake': '長くなる体を避けて進む。私のスネーク、計画経済のように',
    'pacman4console': '迷路を駆け抜ける。私が追手をかわす、ソ連式逃走術',
    'robots': '追うロボットをかわす。私の生き残り、包囲網を突破できるか',
    'twenty48': 'タイルを合体させて2048へ。私の盤面、計画経済のように整う',
    'minesweeper': '地雷を推理して安全を開く。私の論理、西側の勘より正確だ',
    'sokoban': '箱をゴールへ運ぶ。私の最短手順、無駄な一歩はない',
    'connect4': '四つ並べる先読み勝負。私の一手、同志諸君も見ていて',
    'astroterm': 'ターミナルに広がる星空。私のプラネタリウム、宇宙の計画を映す',
    'chess-tui': '盤上に名局を再生。私のチェス、一手ごとに歴史が動く',
    'pokete': '野生のPoketeを捕まえて育てる。私の旅、最強トレーナーへの道',
    'wumpus': '洞窟の奥に潜むWumpusを狙う。私の矢、一発で仕留める',
    'awkaster': 'AWKのレイキャスターでダンジョン攻略。私の射撃、壁の向こうまで届く',
    'astra': 'ASCIIの3D都市を自動で巡回。私の街、夜明けと雨も計画のうち',
    'toire-go': '私が限界寸前の主人公をトイレへ導く。一跳びも無駄にしない',
    'paper-view': '私の売買判断を観察。仮想資金と本番資金で資本主義の綻びを検証',
    'mystery-view': '視聴者参加の推理ゲーム。私と同志諸君で犯人を暴こう',
    'stock-paper-view': '仮想資金で株を売買。私が資本主義の綻びを検証する',
    'fx-paper-view': '仮想資金で為替を売買。私が西側通貨の揺れを観察する',
    'research-paper-view': '私が論文を読み解く。知識は同志諸君で分かち合おう',
    'ai-civilization-observer-view': 'AIたちが築く文明を観察。私の計画経済と見比べよう',
    'tsuitate-view': '相手の駒が見えない将棋。私の読みで王を探し出す',
    'othello-view': '同志諸君と私の頭脳戦。盤面を赤く染めたいところだ',
    'puyo-view': '4つ揃えて連鎖を狙う。私の計画に無駄な一手はない',
    'trpg-view': '同志諸君と紡ぐ物語。私が卓を取り仕切る',
    'weather-view': '私が各地の空模様をお届け。雲の動きも計画のうち',
    'yosou-view': '予想の的中を競うランキング。次の王を私が発表する',
    'watch-streak-view': '私が連続視聴の記録を集計。同志諸君の継続を見届ける',
    'doushi-view': '同志諸君のカードを表彰。ランキングを私が発表する',
    'lawsim-view': '架空の共和国に法律を制定。私の条文で社会はどう動くか',
    'jiji-news-view': '気になる時事を私が解説。西側の見出しだけでは足りない',
    'world-history-view': '世界史の転換点を私が解説。歴史も計画のうち',
    'engineering-view': '工学の仕組みを私が解説。知識は共有の富だ',
    'information_engineering-view': '情報工学を私が解説。計算機にも計画経済を',
    'electronics-view': '電子工学を私が解説。回路にも社会主義の理がある',
    'architecture-view': '建築の仕組みを私が解説。柱も計画が支える',
    'meriken-economics-view': '米国経済を私が観察。資本主義の綻びを探る',
    'meriken-business-view': '米国の商売を私が観察。市場の癖を読み解く',
    'international-politics-view': '国際政治を私が解説。西側の思惑も見抜く',
    'physics-view': '物理の原理を私が解説。自然法則は万人のもの',
    'english-view': '英語を私と学ぼう。言葉の壁も計画で越える',
    'geography-world-view': '地図から世界を私が解説。山河も戦略のうち',
    'mega-infrastructure-view': '巨大インフラを私が解説。建設は国家の力だ',
    'math-view': '数学の仕組みを私が解説。証明は修正できない',
}


def challenge_phrase(game: str) -> str:
    return CHALLENGES.get(game, '私がどこまで進めるか。試行錯誤も計画のうちだ')


def _live_hanjuku_progress(state_dir: Path) -> tuple[str, str] | None:
    """This live run's phrase and change marker, fenced by identity and freshness.

    The marker changes only when the cleared count (or the runtime generation)
    changes, so callers re-announce the title when a chapter is cleared without
    polling Twitch every tick.
    """
    from .naming import runtime_id_generation
    state = _json(state_dir / 'game_switch.json')
    active = state.get('active')
    if not isinstance(active, dict) or state.get('phase') != 'ready':
        return None
    generation = active.get('generation')
    runtime_id = active.get('runtime_id')
    if (active.get('game') != 'hanjuku-hero' or type(generation) is not int  # family: original-only
            or runtime_id_generation(runtime_id) != generation
            or not isinstance(active.get('lease_id'), str) or not active['lease_id']):
        return None
    runtime = state_dir / 'runtimes' / runtime_id
    # Do not follow a redirected runtime directory, even to another local run.
    if (state_dir / 'runtimes').is_symlink() or runtime.is_symlink():
        return None
    run = _json(runtime / 'hanjuku_run.json')
    progress = _json(runtime / 'hanjuku_progress.json')
    keys = ('game', 'runtime_id', 'generation', 'lease_id')
    if any(type(row.get(k)) is not type(active[k]) or row.get(k) != active[k]
           for row in (run, progress) for k in keys):
        return None
    digest = run.get('frame_sha256')
    if (type(run.get('schema')) is not int or run['schema'] != 1
            or not isinstance(digest, str) or len(digest) != 64
            or any(c not in '0123456789abcdef' for c in digest)
            or run.get('terminal_candidate') is not False
            or 'terminal_reason' not in run or run['terminal_reason'] is not None):
        return None
    observed = run.get('observed_at')
    if (type(observed) not in (float, int) or not math.isfinite(observed)
            or not 0 <= time.time() - observed <= 60
            or run.get('playing') is not True or run.get('terminal_reason')
            or run.get('terminal_candidate')):
        return None
    cleared = progress.get('cleared')
    digest = progress.get('frame_sha256')
    if (type(progress.get('schema')) is not int or progress['schema'] != 1
            or progress.get('ambiguous') is not False
            or type(cleared) is not int or not 0 <= cleared <= 12
            or not isinstance(digest, str) or len(digest) != 64
            or any(c not in '0123456789abcdef' for c in digest)):
        return None
    if _json(state_dir / 'game_switch.json') != state:
        return None
    marker = f'{generation}:{cleared}'
    if cleared == 12:
        return '全12話突破。私の冒険はここで終わらない', marker
    if cleared == 0:
        return '第1話突破へ。私が将軍と卵で城を攻略する', marker
    return (f'この冒険で第{cleared}話まで突破。'
            f'同志諸君、私は第{cleared + 1}話の先へ', marker)


def _active_hanjuku_progress(state_dir: Path) -> str | None:
    """A past clear in this live run, fenced by identity and a fresh observer."""
    current = _live_hanjuku_progress(state_dir)
    return current[0] if current else None


def hanjuku_progress_marker(state_dir: Path) -> str | None:
    """A bounded marker that changes only when the live run's clear count does.

    ``None`` means there is no trusted live progress, so callers must not treat
    a missing marker as a change. The runtime generation keeps a restarted or
    replaced run from looking like the previous one.
    """
    try:
        current = _live_hanjuku_progress(Path(state_dir))
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        return None
    return current[1] if current else None


def progress_phrase(game: str, state_dir: Path, soren_root: Path) -> str | None:
    """Return a measured past record plus a goal, not a claimed current score.

    Missing/malformed evidence returns None so the caller can retain a neutral
    fallback. Hanjuku best_cleared is the durable, identity-checked prediction
    ledger; an in-progress chapter is deliberately not counted as cleared.
    """
    try:
        if game == 'sorengame':
            raw = _text(soren_root / 'best_score.txt', 32).strip()
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 9:
                return None
            best = int(raw)
            if best <= 0:
                return None
            return _variant(game, state_dir, (
                f'最高{best:,}点を超える。私の合体計画に無駄はない',
                f'合体の先に建国あり。最高{best:,}点、私が塗り替える',
                f'次の一手で連鎖を狙う。私が{best:,}点の先をひらく',
            ))
        if game == 'hanjuku-hero':  # family: original-only
            try:
                current = _active_hanjuku_progress(state_dir)
                if current:
                    return current
            except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
                pass
            data = _json(state_dir / 'hanjuku_predictions.json')
            best = data.get('best_cleared')
            if type(data.get('schema')) is not int or data['schema'] != 1:
                return None
            if type(best) is not int or not 1 <= best <= 12:
                return None
            if best == 12:
                return '全12話突破の記録がある。もう一度、私の冒険を始めよう'
            return _variant(game, state_dir, (
                f'第{best}話突破の記録から、第{best + 1}話へ再挑戦。私に計画あり',
                f'過去最高は第{best}話突破。私と将軍と卵で第{best + 1}話を目指す',
                f'第{best}話突破の記録を越える。次は私が城を落とす番だ',
            ))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return None
    return None
