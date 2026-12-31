"""Headless match runner for external command brains (token-free).

Drives any CommandBrain-protocol script (stdin Observation JSON -> stdout
actions JSON) through real matches inside a throwaway tmux session, so a
bot sees exactly what the live agent loop sees.  Nothing here touches
game-switch state, the production session, or the stream.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import stat as stat_module
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..tmux import eval_tmux_argv
from ..eval_tmux import kill_session, pane_pids, record_pane, register, release

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x0e\x0f]")


def _tmux(args: list[str]) -> subprocess.CompletedProcess:
    # The headless evaluation only needs a terminfo entry that exists on the
    # host. A caller's TERM (for example xterm-ghostty over SSH) is not
    # installed everywhere and made tmux fail before the first pane existed.
    # Evaluations use their own tmux server, never the production one
    # (Issue #1280).
    env = dict(os.environ)
    env["TERM"] = "xterm"
    return subprocess.run(eval_tmux_argv(args), capture_output=True, text=True, env=env)


def _run_bot_once(
    bot_cmd: list[str],
    cwd: str,
    obs: dict,
    env: dict | None,
    timeout_s: float,
) -> list[dict]:
    """Run the bot subprocess for one observation; return raw action dicts."""
    proc_env = dict(os.environ)
    if env:
        proc_env.update(env)
    try:
        proc = subprocess.run(
            bot_cmd,
            input=json.dumps(obs, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
            env=proc_env,
        )
    except subprocess.TimeoutExpired:
        return []
    if proc.returncode != 0:
        return []
    try:
        data = json.loads(proc.stdout[proc.stdout.index("{") :])
    except (ValueError, IndexError):
        return []
    if isinstance(data, dict) and "actions" in data:
        data = data["actions"]
    if isinstance(data, dict):
        return [data]
    return data if isinstance(data, list) else []


def _send_actions(session: str, actions: list[dict]) -> None:
    for item in actions:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "key":
            keys = item.get("keys") or []
            if keys:
                _tmux(["send-keys", "-t", session, *[str(k) for k in keys]])
        elif kind == "text":
            text = item.get("text") or ""
            if text:
                _tmux(["send-keys", "-t", session, "-l", str(text)])
        elif kind == "wait":
            try:
                time.sleep(max(int(item.get("ms", 0)), 0) / 1000)
            except (TypeError, ValueError):
                pass
        # pad/special/mouse are not drivable on a tmux text pane: ignore.


def run_bot_matches(
    *,
    label: str,
    binary: list[str],
    bot_cmd: list[str],
    cwd: str,
    cols: int,
    rows: int,
    boot_sleep_s: float = 2.0,
    start_keys: list[str] | None = None,
    retry_keys: list[str] | None = None,
    game_over_res: list[str],
    score_res: list[str],
    matches: int = 3,
    interval_s: float = 0.7,
    max_turns: int = 3000,
    bot_timeout_s: float = 10.0,
    env: dict | None = None,
    color_meta_key: str | None = None,
    score_reset_ends_match: bool = False,
) -> dict:
    """Play ``matches`` matches with a command brain; report scores."""
    over = [re.compile(p) for p in game_over_res]
    score_pats = [re.compile(p) for p in score_res]
    session = f"evalr-{os.getpid()}-{int(time.time() * 1000) % 1000000}"
    register()
    _tmux(["kill-session", "-t", f"={session}"])
    created = _tmux(
        ["new-session", "-d", "-x", str(cols), "-y", str(rows), "-s", session,
         shlex.join(binary)]
    )
    if created.returncode != 0:
        raise RuntimeError(f"評価用セッションの起動に失敗しました: {created.stderr.strip()}")
    for pane in pane_pids(_tmux, session):
        record_pane(pane)

    def capture() -> tuple[str, dict]:
        if color_meta_key:
            got = _tmux(["capture-pane", "-e", "-N", "-p", "-t", session])
            colored = got.stdout if got.returncode == 0 else ""
            if colored:
                return ANSI_ESCAPE_RE.sub("", colored), {color_meta_key: colored}
        got = _tmux(["capture-pane", "-p", "-t", session])
        return (got.stdout if got.returncode == 0 else ""), {}

    def is_over(text: str) -> bool:
        return any(p.search(text) for p in over)

    def parse_score(text: str) -> int | None:
        best = None
        for pat in score_pats:
            for m in pat.finditer(text):
                try:
                    value = int(m.group(1).replace(",", ""))
                except (ValueError, IndexError):
                    continue
                if best is None or value > best:
                    best = value
        return best

    def send_key(key: str) -> None:
        if key in ("Enter", "Space", "Up", "Down", "Left", "Right", "Escape", "Tab", "BSpace"):
            _tmux(["send-keys", "-t", session, key])
        elif len(key) == 1:
            _tmux(["send-keys", "-t", session, "-l", key])
        else:
            _tmux(["send-keys", "-t", session, key])

    results = []
    try:
        time.sleep(boot_sleep_s)
        for key in start_keys or []:
            send_key(key)
            time.sleep(interval_s)
        for _ in range(matches):
            turns = 0
            score = None
            last_score = None
            reset_detected = False
            while turns < max_turns:
                time.sleep(interval_s)
                text, obs_meta = capture()
                if not text and _tmux(["list-panes", "-t", session]).returncode != 0:
                    break  # session gone (process exited on its own)
                if is_over(text):
                    score = parse_score(text)
                    break
                seen = parse_score(text)
                if seen is not None:
                    if score_reset_ends_match and last_score is not None and seen < last_score:
                        # Some games accept any in-flight gameplay key on their end
                        # screen and immediately begin the next match.  The poller
                        # can then miss the end screen entirely.  Their match score
                        # is monotonic, so a drop is the first observable proof that
                        # the previous match ended; preserve its high-water mark
                        # instead of attributing the new match's smaller score to it.
                        score = last_score
                        reset_detected = True
                        break
                    last_score = seen
                obs = {"game": label, "text": text}
                if obs_meta:
                    obs["meta"] = obs_meta
                actions = _run_bot_once(
                    bot_cmd, cwd, obs, env, bot_timeout_s
                )
                if actions:
                    _send_actions(session, actions)
                turns += 1
            else:
                score = parse_score(capture()[0])
            if score is None:
                # cutoff/transition frames may hide the status line; fall
                # back to the last score actually seen alive.
                score = last_score
            results.append({"score": score, "turns": turns, "maxed": turns >= max_turns})
            if _ >= matches - 1:
                break
            if reset_detected:
                # The drop was observed only because the next match had already
                # begun.  Sending the retry key now would inject an extra input
                # into that live match rather than performing a transition.
                continue
            for key in retry_keys or []:
                send_key(key)
                time.sleep(max(interval_s * 2, 0.5))
                if not is_over(capture()[0]):
                    break
    finally:
        kill_session(_tmux, session)
        release()
    scores = [r["score"] for r in results if isinstance(r.get("score"), int)]
    return {
        "game": label,
        "matches": results,
        "mean_score": (sum(scores) / len(scores)) if scores else None,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="docich.resolver.bot_eval", description="外部botのヘッドレス実戦評価 (トークン不要)"
    )
    ap.add_argument("game")
    ap.add_argument("--config", default="config/docich.toml")
    ap.add_argument("--matches", type=int, default=3)
    ap.add_argument("--interval-ms", type=int, default=None,
                    help="判断周期 (未指定: preset の interval_s、無ければ 700)")
    ap.add_argument("--max-turns", type=int, default=None,
                    help="1試合の手数上限 (未指定: preset の max_turns、無ければ 3000)")
    ap.add_argument("--bot-timeout-s", type=float, default=10.0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[3]
    from ..adapters.cli_game import cli_cols, cli_command_list, cli_rows
    from ..config import load_game, load_global

    g = load_global(repo_root, Path(args.config))
    game = load_game(g, args.game)
    presets = _bot_presets()
    if args.game not in presets:
        raise SystemExit(f"bot preset がありません: {args.game} (対応: {sorted(presets)})")
    preset = presets[args.game]
    cmd = preset["command"](args.game)  # 名前を渡す (GameConfig ではない)
    run_kwargs = dict(preset["run_kwargs"])
    if args.interval_ms is not None:
        run_kwargs["interval_s"] = args.interval_ms / 1000
    if args.max_turns is not None:
        run_kwargs["max_turns"] = args.max_turns
    summary = run_bot_matches(
        label=args.game,
        binary=cmd,
        bot_cmd=preset["bot_cmd"],
        cwd=str(repo_root),
        cols=cli_cols(game),
        rows=cli_rows(game),
        matches=args.matches,
        bot_timeout_s=args.bot_timeout_s,
        **run_kwargs,
    )
    print(json.dumps(summary, ensure_ascii=False))
    if args.out:
        Path(args.out).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


def _bot_presets() -> dict:
    import sys

    exe = sys.executable
    return {
        "nsnake": {
            "command": lambda game: _resolve_binary(game),
            "bot_cmd": [exe, "brains/nsnake/brain.py"],
            "accept_maxed": True,
            "run_kwargs": {
                "boot_sleep_s": 2.0,
                # Production enters Game Settings before every run and selects
                # Starting Speed 3 (games/cli-wrappers/nsnake_docich.sh).  The
                # raw binary otherwise boots at Speed 1, which would tune the
                # brain for a slower reaction-time regime than the live corner.
                # This fixed key path mirrors the wrapper's verified menu flow:
                # settings -> speed field -> 3 -> back -> Arcade Mode.
                "start_keys": [
                    "Home", "Down", "Down", "Enter",
                    "Home", "Down", "3", "Home", "Enter",
                    "Home", "Enter",
                ],
                "retry_keys": ["Enter"],
                "game_over_res": [r"Game Over"],
                # The status line contains both Hi-Score and Score.  Exclude
                # the persistent high-score prefix so a previous match cannot
                # become a floor that hides the current match's real score.
                "score_res": [r"(?<!Hi-)Score\s+([0-9]+)"],
                # Snake is intentionally evaluated as a bounded survival
                # episode: a safe brain can outlive the corner window and
                # therefore never display Game Over.
                # Speed 3 advances the snake every 500ms, which is also the
                # live [agent] interval.  Keep the same cadence here: faster
                # polling would queue multiple direction updates inside one
                # movement tick and tune a control regime production cannot use.
                # 600 turns at 500ms preserves the old five-minute evaluation
                # window from 1500 turns at 200ms.
                "interval_s": 0.5,
                "max_turns": 600,
            },
        },
        "ninvaders": {
            "command": lambda game: _resolve_binary(game),
            "bot_cmd": [exe, "brains/ninvaders/brain.py"],
            "run_kwargs": {
                "boot_sleep_s": 2.0,
                "start_keys": ["Space"],
                "retry_keys": ["Space"],
                # nInvaders has no "Game Over" screen: a finished match goes
                # straight back to the title (measured on the real binary), so
                # "Game Over" never matched and every match ran to the turn cap.
                "game_over_res": [r"Press SPACE to start"],
                "score_res": [r"Score:\s*([0-9]+)"],
                # Same decision cadence as the live brain ([agent] interval_ms=250):
                # bombs fall ~8 rows/s, so the 0.7s default would evaluate a
                # different game from the one that is broadcast.
                "interval_s": 0.2,
                "max_turns": 1500,
                # Space is both fire and the title-screen start key, so a key
                # already in flight can skip the title and reset Score before
                # the evaluator observes it.
                "score_reset_ends_match": True,
            },
        },
        "bastet": {
            "command": lambda game: _resolve_bastet_binary(game),
            "bot_cmd": [exe, "brains/bastet/brain.py"],
            "accept_maxed": True,
            "run_kwargs": {
                "boot_sleep_s": 2.0,
                "start_keys": ["Enter"],
                "retry_keys": ["Enter", "Enter", "Enter"],
                "game_over_res": [
                    r"Try again!", r"high score", r"High score",
                    # A fresh high-score table can be reached before the poller
                    # sees the modal because the brain's final hard-drop Enter is
                    # already in flight.  The table itself is therefore an end
                    # frame too; waiting for a literal "high score" caption that
                    # the real 0.43 pane does not render strands the evaluation.
                    r"\*\*Normal difficulty\*\*",
                    r"Play! \(normal version\)", r"enter your name",
                ],
                "score_res": [r"Score:\s*([0-9]+)"],
                "interval_s": 0.3,
                "max_turns": 1200,
                "color_meta_key": "bastet_color_text",
                # Every placement ends with Enter.  When the final drop also
                # acknowledges the game-over flow, the next match can begin before
                # the poller observes any end frame.  Bastet scores are monotonic
                # inside one match, so the reset is the first reliable proof.
                "score_reset_ends_match": True,
            },
        },
        "moon-buggy": {
            "command": lambda game: _resolve_binary(game),
            "bot_cmd": [exe, "brains/moon-buggy/brain.py"],
            "accept_maxed": True,
            "run_kwargs": {
                "boot_sleep_s": 2.0,
                "start_keys": ["y"],
                "retry_keys": ["Enter", "y"],
                "game_over_res": [r"new game", r"enter your name"],
                "score_res": [r"score:\s*([0-9]+)"],
                "interval_s": 0.2,
                "max_turns": 1500,
            },
        },
        "pacman4console": {
            "command": lambda game: _resolve_binary(game),
            "bot_cmd": [exe, "brains/pacman4console/brain.py"],
            "accept_maxed": True,
            "run_kwargs": {
                "boot_sleep_s": 2.0,
                "start_keys": ["Space"],
                "retry_keys": ["Space"],
                "game_over_res": [r"Game Over"],
                "score_res": [r"Score:\s*([0-9]+)"],
                "interval_s": 0.15,
                "max_turns": 1800,
                # pacman4console restarts on almost any key after Game Over.
                # The movement brain can therefore skip the end dialog before
                # the evaluator polls it, making the new match's reset Score
                # the only visible end marker.
                "score_reset_ends_match": True,
            },
        },
    }


def bot_preset(g, game: str) -> dict:
    """corner_improve 用の評価プリセット (生バイナリ＋bot_eval 自前の遷移キー)。

    cols/rows は config/games/*.toml と同じ端末サイズを使う。
    """
    presets = _bot_presets()
    if game not in presets:
        raise ValueError(f"bot preset がありません: {game} (対応: {sorted(presets)})")
    dimensions = {
        # pacman4console は最小 29x32 (config/games/pacman4console.toml と同一)。
        "pacman4console": (29, 32),
    }
    cols, rows = dimensions.get(game, (80, 24))
    return {
        # Keep the preset-owned binary factory.  Bastet deliberately differs
        # from the plain /usr/games lookup because evaluation must use the same
        # Drop=13 HOME binding as production; replacing it here would evaluate
        # controls that the live wrapper never uses.
        "binary": presets[game]["command"],
        "bot_cmd": presets[game]["bot_cmd"],
        "cols": cols,
        "rows": rows,
        "accept_maxed": bool(presets[game].get("accept_maxed", False)),
        "run_kwargs": {
            key: value
            for key, value in presets[game]["run_kwargs"].items()
            if key != "accept_maxed"
        },
    }


def bot_games() -> tuple[str, ...]:
    """bot_eval が対応するゲーム名 (corner_improve の dispatch と単一ソース)。"""
    return tuple(_bot_presets())


def bot_brain_weights_path(game: str) -> Path:
    """Live brain が読む重みファイル (次tickの load_weights() で hot-reload)。

    DOCICH_BOT_BRAIN_DIR で基底ディレクトリを差し替え可能 (テストが run/ を
    汚さず tmp へ書ける)。未設定時は <repo>/run/brain (本番の live brain 既定)。
    """
    base = os.environ.get("DOCICH_BOT_BRAIN_DIR", "").strip()
    root = Path(base).expanduser() if base else Path(__file__).resolve().parents[3] / "run" / "brain"
    return root / game / "weights.json"


def _resolve_binary(game) -> list[str]:
    """評価用の生バイナリ。wrapper (自動再開) ではなくゲーム本体を直接使う。"""
    raw = os.environ.get(f"DOCICH_BOTEVAL_{game.upper()}_BIN", "").strip()
    defaults = {
        "nsnake": "/usr/games/nsnake",
        "ninvaders": "/usr/games/ninvaders",
        "bastet": "/usr/games/bastet",
        "moon-buggy": "/usr/games/moon-buggy",
        "pacman4console": "/usr/games/pacman4console",
    }
    if raw:
        return shlex.split(raw)
    return shlex.split(defaults.get(game, "")) if defaults.get(game) else []


def _resolve_bastet_binary(game) -> list[str]:
    """Bastet binary with the same ordinary-Enter drop binding as production.

    Bastet 0.43 treats curses KEY_ENTER and the character code sent by tmux's
    ordinary Enter differently.  The production wrapper writes ``Drop = 13``
    into an isolated HOME before starting the raw binary; without that binding
    the menus advance while hard-drop inputs never reach gameplay, so weight
    evaluation silently measures a different control regime.  Keep the same
    binding in a small evaluation HOME rather than mutating the operator's
    real ``~/.bastetrc``.  A shared per-user path is deliberate: parallel
    evaluators may share the throwaway high-score file, but every read/write
    remains outside the operator's home and concurrent writes cannot affect
    piece generation.  The directory is owner-only because predictable /tmp
    paths must not become a cross-user symlink target, and the tiny config is
    replaced atomically so concurrent evaluators never read a partial bind.
    """
    command = _resolve_binary(game)
    if not command:
        return command
    default_home = Path(tempfile.gettempdir()) / f"docich-bastet-eval-home-{os.getuid()}"
    raw_home = os.environ.get("DOCICH_BOTEVAL_BASTET_HOME", "").strip()
    # An empty override must mean "use the isolated default", not Path("")
    # (the process cwd).  The evaluator writes .bastetrc and tightens the
    # directory mode, so treating cwd as HOME would mutate an unrelated repo.
    home = Path(raw_home) if raw_home else default_home
    # is_symlink() uses lstat and therefore also catches a dangling symlink;
    # exists() alone would miss it until chmod/config writes followed the link.
    if home.is_symlink() or (home.exists() and not home.is_dir()):
        raise RuntimeError(f"unsafe bastet evaluation home: {home}")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    home_stat = home.lstat()
    if (not stat_module.S_ISDIR(home_stat.st_mode)
            or stat_module.S_ISLNK(home_stat.st_mode)
            or home_stat.st_uid != os.getuid()):
        raise RuntimeError(f"unsafe bastet evaluation home: {home}")
    if home_stat.st_mode & 0o077:
        home.chmod(0o700)
    config = home / ".bastetrc"
    fd, temporary_name = tempfile.mkstemp(dir=home, prefix=".bastetrc.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("Drop = 13\n")
        os.replace(temporary_name, config)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return ["/usr/bin/env", f"HOME={home}", *command]


def bot_default_weights(game: str) -> dict:
    """各 bot brain の既定重み (brain スクリプトの DEFAULT_WEIGHTS と単一ソース)。"""
    import importlib.util

    presets = _bot_presets()
    if game not in presets:
        raise ValueError(f"bot preset がありません: {game}")
    script = Path(__file__).resolve().parents[3] / presets[game]["bot_cmd"][1]
    spec = importlib.util.spec_from_file_location(f"_docich_brain_{game}", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(module.DEFAULT_WEIGHTS)


if __name__ == "__main__":
    sys.exit(main())
