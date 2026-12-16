"""Regression contracts for the controlled NetHack startup in smoke_cli.

Runs 48324991785 / 48329763226 / 48340677339 showed the presenter smoke
racing the live agent through character creation: the switch could land in a
multi-page pre-game prompt and wait the full round-boundary deadline.  The
smoke must drive that bounded startup itself after disabling the concurrent
agent, then send its movement probe only after a complete gameplay frame.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "nethack_smoke_startup.py"


def _module():
    spec = importlib.util.spec_from_file_location("nethack_smoke_startup_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def gameplay_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][40] = "@"
    return "\n".join([
        "",
        *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12",
    ])


def test_controlled_startup_answers_creation_and_stops_at_gameplay():
    module = _module()
    frames = iter([
        "Shall I pick a character for you? [ynq] (y)",
        gameplay_frame(),
    ])
    sent = []

    def observe():
        return next(frames, gameplay_frame())

    result = module.drive_startup(
        observe,
        sent.append,
        timeout_s=5.0,
        clock=iter([0.0, 0.0, 0.5, 1.0, 1.5, 2.0]).__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True
    assert [action.text for action in sent] == ["y"]


def test_tutorial_overlay_is_answered_before_the_movement_probe():
    module = _module()
    tutorial = "Do you want a tutorial? [yn]\n" + gameplay_frame()
    frames = iter([tutorial, gameplay_frame()])
    sent = []

    result = module.drive_startup(
        lambda: next(frames, gameplay_frame()),
        sent.append,
        timeout_s=5.0,
        clock=iter([0.0, 0.0, 0.5, 1.0, 1.5]).__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True
    assert [action.text for action in sent] == ["n"]


def test_post_start_pagers_are_advanced_before_the_movement_probe():
    module = _module()
    rows = [" " * 80 for _ in range(24)]
    player_row = list(rows[13])
    player_row[40] = "@"
    rows[13] = "".join(player_row)
    rows[22] = "HP:16(16)"
    rows[23] = "T:12"
    loose_gameplay = "\n".join(rows)
    pager = "a startup disclosure that continues --More--"
    frames = iter([loose_gameplay, pager, pager, gameplay_frame()])
    sent = []
    clock_values = iter([0.0, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0])

    result = module.drive_startup(
        lambda: next(frames, gameplay_frame()),
        sent.append,
        timeout_s=5.0,
        clock=clock_values.__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True
    assert [action.text for action in sent] == [" "]


def test_intro_pager_with_random_map_glyphs_is_advanced_after_gameplay_state():
    module = _module()
    rows = gameplay_frame().splitlines()
    rows[0] = "                   It is written in the Book of Offler:"
    rows[1] = "                      After the Creation, the cruel god Moloch rebelled"
    rows[2] = "                      against the authority of Marduk the Creator."
    rows[16] = "          |...$.....  --More--"
    intro = "\n".join(rows)
    obs = module.normalize_tty(intro, cols=80, rows=24)
    assert obs.prompt == "unknown"
    assert obs.player is not None

    frames = iter([intro, intro, gameplay_frame()])
    sent = []

    result = module.drive_startup(
        lambda: next(frames, gameplay_frame()),
        sent.append,
        timeout_s=5.0,
        clock=iter([0.0, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5]).__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True
    assert [action.text for action in sent] == [" "]


def test_wrapped_initial_welcome_pager_is_advanced_before_ready():
    module = _module()
    rows = gameplay_frame().splitlines()
    rows[0] = "Hello runnerprobe1, welcome to NetHack!  You are a chaotic elven"
    rows[1] = "Priestess.--More--"
    welcome = "\n".join(rows)

    frames = iter([welcome, welcome, gameplay_frame()])
    sent = []

    result = module.drive_startup(
        lambda: next(frames, gameplay_frame()),
        sent.append,
        timeout_s=5.0,
        clock=iter([0.0, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5]).__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True
    assert [action.text for action in sent] == [" "]


def test_full_width_initial_welcome_does_not_block_controlled_startup():
    module = _module()
    banner = "Konnichi wa docich, welcome to NetHack!  You are a lawful female human Samurai."
    assert len(banner) == 79
    rows = gameplay_frame().splitlines()
    rows[0] = banner
    rows[1] = " " * 24 + "---------"
    frame = "\n".join(rows)
    obs = module.normalize_tty(frame, cols=80, rows=24)
    assert obs.prompt == "unknown"

    result = module.drive_startup(
        lambda: frame,
        lambda _action: None,
        timeout_s=2.0,
        clock=iter([0.0, 0.0, 0.5]).__next__,
        sleep=lambda _seconds: None,
    )

    assert result is True


def test_wrapped_initial_welcome_does_not_block_controlled_startup():
    module = _module()
    banner = "Salutations runner, welcome to NetHack!  You are a chaotic male orcish Barbarian."
    assert len(banner) > 80
    rows = gameplay_frame().splitlines()
    rows[0] = banner[:80]
    rows[1] = " " * 24 + "---------"
    frame = "\n".join(rows)
    obs = module.normalize_tty(frame, cols=80, rows=24)
    assert obs.prompt == "unknown"

    assert module.gameplay_ready(obs) is True


def test_other_unknown_gameplay_prompts_are_not_ready():
    module = _module()
    rows = gameplay_frame().splitlines()
    rows[0] = "Unknown question?"
    obs = module.normalize_tty("\n".join(rows), cols=80, rows=24)

    assert obs.prompt == "unknown"
    assert module.gameplay_ready(obs) is False


def test_controlled_startup_timeout_carries_no_raw_screen_text():
    module = _module()
    secretish = "unknown prompt PRIVATE_SENTINEL"
    clock_values = iter([0.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    with pytest.raises(module.StartupTimeoutError) as caught:
        module.drive_startup(
            lambda: secretish,
            lambda _action: None,
            timeout_s=2.0,
            clock=clock_values.__next__,
            sleep=lambda _seconds: None,
        )

    message = str(caught.value)
    assert "PRIVATE_SENTINEL" not in message
    assert "state=" in message


def test_smoke_disables_the_concurrent_agent_and_invokes_the_controlled_driver():
    smoke = (ROOT / "scripts" / "smoke_cli.sh").read_text(encoding="utf-8")
    assert 'section == "[agent]"' in smoke
    assert 'enabled = false' in smoke
    assert "nethack_smoke_startup.py" in smoke
    assert "sleep 4" not in smoke


def test_presenter_workflow_tracks_the_startup_driver():
    workflow = (ROOT / ".github" / "workflows" / "presenter-paths-smoke.yml").read_text(encoding="utf-8")
    assert workflow.count("scripts/nethack_smoke_startup.py") == 2
