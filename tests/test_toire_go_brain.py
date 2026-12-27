import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "brains" / "toire-go" / "brain.py"

sys.path.insert(0, str(ROOT / "src"))

from docich.actions import parse_actions  # noqa: E402
from docich.corner_catalog import load_catalog  # noqa: E402
from docich.config import load_game, load_global  # noqa: E402

def run_brain(obs, state_path, extra_env=None):
    env = {
        **os.environ,
        "DOCICH_TOIRE_STATE_FILE": str(state_path),
        **(extra_env or {}),
    }
    proc = subprocess.run(
        [sys.executable, str(BRAIN)],
        input=json.dumps({"game": "toire-go", **obs}),
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
    )
    assert proc.stderr == ""
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert isinstance(parse_actions(payload), list)
    return payload["actions"]

def blank_image(path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    image.save(path)
    return path

def stage2_image(path, *, red=False, toilet=False):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    # The canvas is 640px wide and centered in the 1280px browser viewport.
    # Stage 2 draws large cyan/white window strips in the upper half.
    for x in range(330, 950, 80):
        draw.rectangle((x, 45, x + 55, 125), fill=(0, 255, 255))
        draw.rectangle((x + 8, 55, x + 47, 95), fill=(255, 255, 255))
    if toilet:
        draw.rectangle((700, 55, 780, 135), fill=(28, 28, 28))
    if red:
        # Only a small bottom HUD line is red; this deliberately is not a
        # full-screen red sprite or background artifact.
        draw.rectangle((330, 405, 430, 411), fill=(255, 0, 0))
    image.save(path)
    return path

def red_hud_image(path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((330, 405, 430, 411), fill=(255, 0, 0))
    image.save(path)
    return path

def stage1_toilet_image(path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((700, 170, 780, 290), fill=(192, 192, 192))
    image.save(path)
    return path

def test_ffmpeg_ppm_decoder_matches_rgb_image(tmp_path):
    pytest.importorskip("PIL.Image")
    import importlib.util

    from PIL import Image, ImageDraw

    spec = importlib.util.spec_from_file_location("toire_brain", BRAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    source = tmp_path / "source.png"
    image = Image.new("RGB", (9, 7), (1, 2, 3))
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 3, 5, 6), fill=(0, 255, 255))
    draw.point((8, 0), fill=(255, 0, 0))
    image.save(source)

    width, height, data = module._read_ffmpeg_rgb_image(str(source))
    assert (width, height) == (9, 7)
    assert data == image.convert("RGB").tobytes()

def test_ffmpeg_ppm_decoder_rejects_malformed_input(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("toire_brain", BRAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    with pytest.raises(ValueError):
        module._read_ffmpeg_rgb_image(str(tmp_path / "missing.png"))

def test_viewport_meta_offsets_canvas_probes(tmp_path):
    pytest.importorskip("PIL.Image")
    import importlib.util

    from PIL import Image, ImageDraw

    spec = importlib.util.spec_from_file_location("toire_brain", BRAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    shot = tmp_path / "viewport.png"
    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Browser window is x=0,y=90,w=960; the 640px canvas starts at x=160.
    draw.rectangle((180, 135, 760, 205), fill=(0, 255, 255))
    image.save(shot)
    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 540},
    })
    assert probes["stage2_cyan"] > 1500

def test_stage1_jump_locks_and_moves_right(tmp_path):
    shot = blank_image(tmp_path / "blank.png")
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    assert actions[0] == {"type": "key", "keys": ["Return"], "hold_ms": 40}
    assert actions[1]["type"] == "tap_seq"
    assert actions[1]["keys"] == ["Right", "space"]
    assert (actions[1]["hold_ms"], actions[1]["gap_ms"], actions[1]["count"]) == (30, 10, 65)
    assert actions[1]["background"] is True
    assert actions[2]["type"] == "tap_seq"
    assert actions[2]["keys"] == ["Shift_L"]
    assert (actions[2]["hold_ms"], actions[2]["gap_ms"], actions[2]["count"]) == (100, 200, 9)
    assert actions[2]["background"] is True

def test_stage1_toilet_stops_jump_and_aligns_until_clear(tmp_path):
    shot = stage1_toilet_image(tmp_path / "stage1-toilet.png")
    state = tmp_path / "state.json"
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert "Left" in move["keys"]
    assert "Down" in move["keys"]
    assert "Right" not in move["keys"]
    assert "space" not in move["keys"]
    assert move["hold_ms"] == 100
    run_brain({"ts": 1000.5, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1001.0, "screenshot": str(shot)}, state)
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert move["keys"] == ["Down"]
    actions = run_brain({"ts": 1001.5, "screenshot": str(shot)}, state)
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert move["keys"] == ["Down"]

def test_stage1_red_warning_stops_jump_and_aligns(tmp_path):
    shot = red_hud_image(tmp_path / "stage1-red.png")
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert "Left" in move["keys"]
    assert "Down" in move["keys"]
    assert "space" not in move["keys"]

def test_stage2_first_cycle_moves_up_without_jump(tmp_path):
    shot = stage2_image(tmp_path / "stage2.png")
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert move["keys"][:2] == ["Right", "Up"]
    assert "space" not in move["keys"]
    assert move["hold_ms"] == 280

def test_stage2_aligned_cycle_jump_locks(tmp_path):
    shot = stage2_image(tmp_path / "stage2.png")
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1000.5, "screenshot": str(shot)}, state)
    assert any("Up" in action.get("keys", []) for action in actions)
    actions = run_brain({"ts": 1001.0, "screenshot": str(shot)}, state)
    assert actions[0]["type"] == "tap_seq"
    assert actions[0]["keys"] == ["Right", "space"]
    assert (actions[0]["hold_ms"], actions[0]["gap_ms"], actions[0]["count"]) == (30, 10, 65)
    assert actions[0]["background"] is True
    assert actions[1]["keys"] == ["Shift_L"]
    assert actions[2]["keys"] == ["Up"]
    assert actions[2]["background"] is True

def test_stage2_red_warning_stops_jump_and_forces_dash(tmp_path):
    normal = stage2_image(tmp_path / "stage2.png")
    red = stage2_image(tmp_path / "stage2-red.png", red=True)
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(normal)}, state)
    run_brain({"ts": 1000.5, "screenshot": str(normal)}, state)
    actions = run_brain({"ts": 1001.0, "screenshot": str(normal)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    # Once the fixed 500cm warning is visible, jump input stops immediately
    # and Shift is forced even on a cycle where the normal duty cycle is off.
    actions = run_brain({"ts": 1001.5, "screenshot": str(red)}, state)
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert "space" not in move["keys"]
    assert "Up" in move["keys"]
    assert "Shift_L" in move["keys"]
    assert move["hold_ms"] == 480

def test_stale_gap_restarts_stage_memory(tmp_path):
    shot = stage2_image(tmp_path / "stage2.png")
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    run_brain({"ts": 1000.5, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1030.0, "screenshot": str(shot)}, state)
    move = next(action for action in actions if action["keys"] != ["Return"])
    assert move["keys"][:2] == ["Right", "Up"]
    assert "space" not in move["keys"]

@pytest.mark.parametrize("raw", ["not json", "", "[]", "null", "{}"])
def test_bad_input_is_bounded_no_action(raw, tmp_path):
    proc = subprocess.run(
        [sys.executable, str(BRAIN)],
        input=raw,
        capture_output=True,
        text=True,
        timeout=10,
        env={**os.environ, "DOCICH_TOIRE_STATE_FILE": str(tmp_path / "state.json")},
    )
    assert proc.returncode == 2
    assert proc.stderr == ""
    assert json.loads(proc.stdout) == {"actions": []}

def test_production_rotation_contains_toire_go_browser_corner():
    live = load_global(ROOT, ROOT / "config" / "docich.soren-live.toml")
    corner = next(item for item in load_catalog(live) if item.id == "toire-go")
    assert corner.adapter == "game"
    assert corner.game == "toire-go"
    assert corner.target_matches is None
    assert corner.duration_class == "short"
    game = load_game(live, "toire-go")
    assert game.adapter == "browser"
    assert game.raw["browser"]["window_pattern"] == "トイレへGO"
    assert game.raw["browser"]["extra_args"] == ["--enable-unsafe-swiftshader"]
    assert game.raw["lifecycle"]["require_round_boundary"] is False
