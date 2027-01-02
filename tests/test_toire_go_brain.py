import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "brains" / "toire-go" / "brain.py"

sys.path.insert(0, str(ROOT / "src"))

from docich.actions import parse_actions  # noqa: E402
from docich.corner_catalog import load_catalog  # noqa: E402
from docich.config import load_game, load_global  # noqa: E402
from docich.adapters.browser import validate_browser_preflight  # noqa: E402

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


def load_brain_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("toire_brain", BRAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def draw_digit_rows(path, left, top, rows, color):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    image = Image.open(path).convert("RGB")
    for yy, row in enumerate(rows):
        for xx in range(16):
            if row & (1 << (15 - xx)):
                image.putpixel((left + xx, top + yy), color)
    image.save(path)
    return path

def draw_digit2(path, left, top):
    return draw_digit_rows(path, left, top, load_brain_module().DIGIT2_ROWS, (255, 0, 0))

def draw_digit6(path, left, top):
    return draw_digit_rows(path, left, top, load_brain_module().DIGIT6_ROWS, (0, 0, 0))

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

def test_fitted_canvas_meta_reconstructs_scaled_probes(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    module = load_brain_module()
    canvas_path = tmp_path / "logical-canvas.png"
    canvas = Image.new("RGB", (640, 420), (255, 255, 255))
    canvas.save(canvas_path)
    draw_digit6(canvas_path, 78 + module.FITTED_DIGIT_X_SHIFT, 384 + module.FITTED_DIGIT_Y_SHIFT)
    canvas = Image.open(canvas_path).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    # A sprite at internal x=100,y=60 has its leftmost skin pixel 10 internal
    # pixels right and 6 internal pixels down, scaled by two on the logical
    # 640x420 canvas.
    probe_x = 100 + module.FITTED_PROBE_X_SHIFT
    draw.rectangle((2 * (probe_x + 10), 2 * (60 + 6),
                    2 * (probe_x + 10) + 3, 2 * (60 + 6) + 4), fill=(255, 162, 117))

    # fit_game_canvas hides the shell content that otherwise reserves 30px;
    # in this 960x540 viewport the scaled canvas fills the height exactly and
    # is horizontally centered.  Vertical centering is covered separately.
    scale = min(960 / 640, 540 / 420)
    scaled = canvas.resize((round(640 * scale), round(420 * scale)), Image.Resampling.NEAREST)
    image = Image.new("RGB", (1280, 720), (255, 255, 255))
    left = round((960 - 640 * scale) / 2)
    image.paste(scaled, (left, 90))
    shot = tmp_path / "fitted.png"
    image.save(shot)

    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 540},
        "browser_fit_game_canvas": True,
    })
    assert probes["restart_digit_diff"] <= 28
    assert abs(probes["player_x"] - 100) <= 2
    assert abs(probes["player_y"] - 60) <= 2


def test_fitted_canvas_crop_centers_vertical_letterbox():
    module = load_brain_module()
    crop = module._fitted_canvas_crop({
        "browser_window": {"x": 0, "y": 90, "width": 640, "height": 600},
        "browser_fit_game_canvas": True,
    })
    assert crop == (0, 180, 640, 420)


def test_player_position_uses_viewport_canvas_coordinates(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    shot = tmp_path / "player.png"
    image = Image.new("RGB", (1280, 720), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Browser x=0,y=90,width=960 means canvas_left=160,canvas_top=120.  A
    # sprite at internal x=100,y=60 has its leftmost skin pixel 10 internal
    # pixels right and 6 internal pixels down, scaled by two.
    draw.rectangle((160 + 2 * (100 + 10), 120 + 2 * (60 + 6),
                    160 + 2 * (100 + 10) + 3, 120 + 2 * (60 + 6) + 4), fill=(255, 162, 117))
    image.save(shot)
    module = load_brain_module()
    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
    })
    assert probes["player_x"] == 100
    assert probes["player_y"] == 60

def test_stage1_jump_locks_with_continuous_bounded_inputs(tmp_path):
    module = load_brain_module()
    shot = blank_image(tmp_path / "blank.png")
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    assert actions[0] == {
        "type": "tap_seq", "keys": ["Return"], "hold_ms": 40,
        "gap_ms": 0, "count": 1, "background": True,
    }
    assert actions[1]["type"] == "tap_seq"
    assert actions[1]["keys"] == ["space"]
    assert (actions[1]["hold_ms"], actions[1]["gap_ms"], actions[1]["count"]) == (module.SPACE_PULSE_HOLD_MS, module.SPACE_PULSE_GAP_MS, module.SPACE_PULSES)
    assert actions[1]["background"] is True
    assert actions[2]["type"] == "tap_seq"
    assert actions[2]["keys"] == ["Shift_L"]
    assert (actions[2]["hold_ms"], actions[2]["gap_ms"], actions[2]["count"]) == (100, 100, 35)
    assert actions[2]["background"] is True

def test_space_pulse_grid_stays_dense_and_bounded():
    module = load_brain_module()
    cycle_ms = module.SPACE_PULSE_HOLD_MS + module.SPACE_PULSE_GAP_MS
    nominal_ms = cycle_ms * module.SPACE_PULSES
    assert cycle_ms <= 30
    assert 9000 <= nominal_ms <= 10000


def test_continuous_run_horizontal_targeting():
    module = load_brain_module()
    right = module.continuous_run_actions(0.0)
    assert any(action["keys"] == list(module.RIGHT_KEYS) for action in right)
    centered = module.continuous_run_actions(module.STAGE1_NORMAL_X)
    assert not any(action["keys"] in (list(module.RIGHT_KEYS), list(module.LEFT_KEYS)) for action in centered)
    left = module.continuous_run_actions(280.0, target_x=module.STAGE2_NORMAL_X)
    assert any(action["keys"] == list(module.LEFT_KEYS) for action in left)


def test_stage2_normal_run_moves_back_left_for_moving_toilet_time(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": module.STAGE2_CYAN_MIN,
            "red_hud": 0,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": module.STAGE1_NORMAL_X,
            "player_y": 100.0,
        },
    )
    actions, _state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=tmp_path / "state.json")
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)

def test_stage1_red_warning_cancels_jump_until_clear(tmp_path):
    shot = red_hud_image(tmp_path / "stage1-red.png")
    state = tmp_path / "state.json"
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    # Residual pre-boss obstacles still cross the screen after the red 500cm
    # phase begins.  The brain first keeps the collision-skipping jump chain
    # alive for a bounded grace period instead of landing immediately.
    assert any("space" in action.get("keys", []) for action in actions)
    assert any("Shift_L" in action.get("keys", []) for action in actions)
    actions = run_brain({"ts": 1009.9, "screenshot": str(shot)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    # Without player-x evidence the brain cannot prove the runner is beyond
    # the fixed boss, so the old time-only cancel is only a bounded fallback.
    actions = run_brain({"ts": 1010.1, "screenshot": str(shot)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    run_brain({"ts": 1020.0, "screenshot": str(shot)}, state)
    run_brain({"ts": 1030.0, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1034.9, "screenshot": str(shot)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    actions = run_brain({"ts": 1035.1, "screenshot": str(shot)}, state)
    cancel = next(action for action in actions if action["type"] == "key")
    assert cancel["keys"] == ["Return"]
    assert cancel["hold_ms"] == 40
    assert not any("space" in action.get("keys", []) for action in actions)
    assert not any("Shift_L" in action.get("keys", []) for action in actions)
    actions = run_brain({"ts": 1035.6, "screenshot": str(shot)}, state)
    assert not any("space" in action.get("keys", []) for action in actions)

def test_stage1_toilet_sprite_is_a_finish_fallback(tmp_path):
    module = load_brain_module()
    shot = stage1_toilet_image(tmp_path / "stage1-toilet.png")
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    run_brain({"ts": 1014.0, "screenshot": str(shot)}, state)
    run_brain({"ts": 1028.0, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1035.1, "screenshot": str(shot)}, state)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    # docich#8736 item10: 1 tick の欠測では UP を発火しない (帯外張り付き防止)。
    assert not any(action["keys"] == list(module.UP_KEYS) for action in actions)
    # 欠測が続くなら従来の楽観フォールバック (デッドロック回避) が効く。
    actions = run_brain({"ts": 1035.2, "screenshot": str(shot)}, state)
    assert any(action["keys"] == list(module.UP_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)

def stage1_finish_probe(player_x, enemy_x=None):
    return {
        "stage2_cyan": 0,
        "red_hud": 8,
        "stage1_toilet": 0,
        "distance_finish_diff": 999,
        "restart_digit_diff": 999,
        "player_x": player_x,
        "player_y": 100.0,
        "stage2_man_x": 250.25,
        "stage2_man_y": 95.0,
        "stage2_car_x": 250.25,
        "stage2_car_y": 95.0,
        # The fixed toilet itself produces these stage-2 dark-probe values.
        # They must not count as stage-1 enemy evidence; the stage-1-specific
        # sprite-color probes below are authoritative for this decision.
        "stage2_red_enemy_x": None,
        "stage1_man_x": enemy_x,
        "stage1_car_x": None,
    }


def test_stage1_finish_cancels_before_fixed_grace_after_sustained_enemy_clear(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage1_finish_probe(module.STAGE1_FINISH_BOSS_SAFE_X),
    )
    state_path = tmp_path / "state.json"
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage1_enemy_clear_ticks"] == 1
    assert any("space" in action.get("keys", []) for action in actions)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage1_enemy_clear_ticks"] == 2
    assert any("space" in action.get("keys", []) for action in actions)
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage1_enemy_clear_ticks"] == 3
    assert state["stage1_cancel_sent"] is True
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage1_finish_ahead_enemy_preserves_fixed_grace(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"enemy_x": 250.0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage1_finish_probe(module.STAGE1_FINISH_BOSS_SAFE_X, reading["enemy_x"]),
    )
    state_path = tmp_path / "state.json"
    for tick in range(4):
        actions, state = module.decide(
            {"ts": 1000.0 + tick * 0.3, "screenshot": "unused.png"}, state_path=state_path,
        )
        assert state["stage1_enemy_clear_ticks"] == 0
        assert any("space" in action.get("keys", []) for action in actions)
        assert state.get("stage1_cancel_sent") is not True

    actions, state = module.decide({"ts": 1009.9, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)
    assert state.get("stage1_cancel_sent") is not True
    actions, state = module.decide({"ts": 1010.1, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage1_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage1_finish_enemy_behind_does_not_block_early_cancel(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage1_finish_probe(module.STAGE1_FINISH_BOSS_SAFE_X, 180.0),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage1_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage1_finish_missing_player_does_not_count_enemy_clear_evidence(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage1_finish_probe(None),
    )
    state_path = tmp_path / "state.json"
    for tick in range(4):
        actions, state = module.decide(
            {"ts": 1000.0 + tick * 0.3, "screenshot": "unused.png"}, state_path=state_path,
        )
    assert state["stage1_enemy_clear_ticks"] == 0
    assert any("space" in action.get("keys", []) for action in actions)
    assert state.get("stage1_cancel_sent") is not True


def test_stage1_finish_moves_right_while_jump_locked_until_boss_is_clear(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"player_x": 100.0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": 0,
            "red_hud": 8,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": reading["player_x"],
            "player_y": 148.0,
        },
    )
    state = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state)
    actions, _state = module.decide({"ts": 1010.1, "screenshot": "unused.png"}, state_path=state)
    assert any("space" in action.get("keys", []) for action in actions)
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)
    assert not any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)

    reading["player_x"] = module.STAGE1_FINISH_BOSS_SAFE_X - 1
    actions, _state = module.decide({"ts": 1010.2, "screenshot": "unused.png"}, state_path=state)
    assert any("space" in action.get("keys", []) for action in actions)

    reading["player_x"] = module.STAGE1_FINISH_BOSS_SAFE_X
    actions, _state = module.decide({"ts": 1010.3, "screenshot": "unused.png"}, state_path=state)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage2_normal_cycle_uses_continuous_bounded_inputs(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2.png")
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    assert any(action["keys"] == ["space"] and action["hold_ms"] == module.SPACE_PULSE_HOLD_MS for action in actions)
    assert any(action["keys"] == ["Shift_L"] for action in actions)
    assert not any(action["keys"] == list(module.UP_KEYS) for action in actions)

def test_stage2_toilet_probe_reads_internal_x(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2-toilet.png", toilet=True)
    features = module.screenshot_features(str(shot), None)
    assert features["stage2_toilet"] >= module.STAGE2_TOILET_MIN
    assert features["stage2_toilet_x"] == pytest.approx(190.0, abs=2.0)


def draw_stage2_actor(path, *, player_x=10.0, player_y=149.0, man=None, car=None):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    def actor_positions(spec):
        if spec is None:
            return ()
        if len(spec) == 2 and all(type(value) in (int, float) for value in spec):
            return (spec,)
        return tuple(spec)

    image = Image.open(path).convert("RGB")
    draw = ImageDraw.Draw(image)
    canvas_left = 320
    canvas_top = 30
    skin_x = canvas_left + 2 * int(player_x + 10)
    skin_y = canvas_top + 2 * int(player_y + 6)
    draw.rectangle((skin_x, skin_y, skin_x + 3, skin_y + 4), fill=(255, 162, 117))
    for x, y in actor_positions(man):
        left = canvas_left + 2 * int(x + 2)
        top = canvas_top + 2 * int(y + 2)
        # The source exact-fill evidence spans gakusei x=2..39 and y=2..52.
        # Using the real span matters because production probes derive sprite
        # x from the component's left edge and sprite y from its top edge.
        draw.rectangle((left, top, left + 75, top + 101), fill=(20, 20, 20))
        # The upstream sprite is not one solid rectangle: its head/torso
        # boundary touches only diagonally in exact-fill pixels.  Reproduce
        # that shape so the component probe must use 8-connectivity to recover
        # the sprite top instead of mistaking the torso for the whole enemy.
        draw.rectangle((left, top, left + 15, top + 29), fill=(255, 255, 255))
        draw.rectangle((left + 56, top, left + 75, top + 29), fill=(255, 255, 255))
        draw.rectangle((left + 16, top + 30, left + 55, top + 31), fill=(255, 255, 255))
    for x, y in actor_positions(car):
        left = canvas_left + 2 * int(x + 3)
        top = canvas_top + 2 * int(y)
        # waru's exact fill spans x=3..41 and y=0..52 at the same two-times
        # browser scale.
        draw.rectangle((left, top, left + 77, top + 105), fill=(15, 15, 15))
    image.save(path)
    return path


def test_stage1_enemy_probes_read_stage1_sprite_positions(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage1-enemies.png")
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    image = Image.open(shot).convert("RGB")
    draw = ImageDraw.Draw(image)
    canvas_left = 320
    canvas_top = 30
    man_x, man_y = 50.0, 40.0
    left = canvas_left + 2 * int(man_x + 2)
    top = canvas_top + 2 * int(man_y + 5)
    draw.rectangle((left, top, left + 73, top + 9), fill=(255, 190, 125))
    car_x, car_y = 80.0, 70.0
    left = canvas_left + 2 * int(car_x)
    top = canvas_top + 2 * int(car_y + 7)
    draw.rectangle((left, top, left + 79, top + 9), fill=(0, 64, 64))
    image.save(shot)

    features = module.screenshot_features(str(shot), None)
    assert features["stage1_man_x"] == pytest.approx(man_x, abs=1.0)
    assert features["stage1_car_x"] == pytest.approx(car_x, abs=1.0)


def test_stage1_enemy_probes_keep_foremost_enemy_when_rear_enemy_remains(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage1-front-rear-enemies.png")
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    image = Image.open(shot).convert("RGB")
    draw = ImageDraw.Draw(image)
    canvas_left = 320
    canvas_top = 30

    # Rear and front sprites of the same type share one exact-color mask.
    # The finish gate must keep the foremost sprite instead of collapsing the
    # mask to the passed rear sprite's left edge.  Rectangles cover the same
    # internal x span as the source sprite fill (man: x=2..38, car: x=0..39).
    for man_x in (50.0, 255.0):
        left = canvas_left + 2 * int(man_x + 2)
        top = canvas_top + 2 * int(40.0 + 5)
        draw.rectangle((left, top, left + 73, top + 9), fill=(255, 190, 125))
    for car_x in (40.0, 245.0):
        left = canvas_left + 2 * int(car_x)
        top = canvas_top + 2 * int(70.0 + 7)
        draw.rectangle((left, top, left + 79, top + 9), fill=(0, 64, 64))
    image.save(shot)

    features = module.screenshot_features(str(shot), None)
    assert features["stage1_man_x"] == pytest.approx(255.0, abs=1.0)
    assert features["stage1_car_x"] == pytest.approx(245.0, abs=1.0)


def test_stage2_enemy_probes_read_bottom_lane_sprite_positions(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2-enemies.png")
    draw_stage2_actor(shot, man=(50.0, 140.0), car=(110.0, 145.0))
    features = module.screenshot_features(str(shot), None)
    assert features["stage2_man_x"] == pytest.approx(50.0, abs=1.0)
    assert features["stage2_man_y"] == pytest.approx(140.0, abs=1.0)
    assert features["stage2_car_x"] == pytest.approx(110.0, abs=1.0)
    assert features["stage2_car_y"] == pytest.approx(145.0, abs=1.0)


def test_stage2_enemy_components_keep_same_type_lanes_separate(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2-same-type-enemies.png")
    # A whole-mask bounding box mixes the front high-lane sprite's x with the
    # rear bottom-lane sprite's y.  Component evidence must keep both sprites
    # separate so the ordinary bottom-lane policy still sees the rear enemy.
    draw_stage2_actor(shot, man=((100.0, 100.0), (60.0, 140.0)))
    features = module.screenshot_features(str(shot), None)

    components = features["stage2_man_components"]
    assert len(components) == 2
    assert components[0][0] == pytest.approx(100.0, abs=1.0)
    assert components[0][1] == pytest.approx(100.0, abs=1.0)
    assert components[1][0] == pytest.approx(60.0, abs=1.0)
    assert components[1][1] == pytest.approx(140.0, abs=1.0)
    assert module.stage2_avoidance_target(features, 10.0) == pytest.approx(105.0, abs=1.0)
    assert module.stage2_avoidance_target(
        features, 10.0, preclimb_window=True,
    ) == pytest.approx(145.0, abs=1.0)


def test_stage2_finish_enemy_blocked_uses_all_typed_components():
    module = load_brain_module()
    probes = {"stage2_man_components": [(0.0, 140.0), (100.0, 140.0)]}
    assert module.stage2_finish_enemy_blocked(probes, 80.0) is True
    probes["stage2_man_components"] = [(0.0, 140.0)]
    assert module.stage2_finish_enemy_blocked(probes, 80.0) is False


def test_stage2_bottom_lane_enemy_crosses_right_while_airborne(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2-enemy-cross.png")
    draw_stage2_actor(shot, man=(50.0, 140.0))
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)


def test_stage2_high_lane_enemy_does_not_change_horizontal_target(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2-high-enemy.png")
    draw_stage2_actor(shot, man=(50.0, 100.0))
    actions = run_brain({"ts": 1000.0, "screenshot": str(shot)}, tmp_path / "state.json")
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)


def test_stage2_avoidance_target_waits_until_enemy_is_close():
    module = load_brain_module()
    probes = {"stage2_man_x": 131.0, "stage2_man_y": 140.0,
              "stage2_car_x": 231.0, "stage2_car_y": 145.0}
    assert module.stage2_avoidance_target(probes, 10.0) is None
    probes["stage2_man_x"] = 100.0
    assert module.stage2_avoidance_target(probes, 10.0) == pytest.approx(145.0)
    probes["stage2_man_x"] = 131.0
    probes["stage2_car_x"] = 180.0
    assert module.stage2_avoidance_target(probes, 10.0) == pytest.approx(225.0)
    probes["stage2_man_y"] = 100.0
    probes["stage2_car_y"] = 100.0
    assert module.stage2_avoidance_target(probes, 10.0) is None


def stage2_approach_features(module, approach_diff, approach_digit=5):
    return {
        "stage2_cyan": module.STAGE2_CYAN_MIN,
        "red_hud": module.RED_HUD_MIN,
        "stage1_toilet": 0,
        "stage2_toilet": 0,
        "stage2_toilet_x": None,
        "stage2_man_x": 100.0,
        "stage2_man_y": 140.0,
        "stage2_car_x": None,
        "stage2_car_y": None,
        "distance_finish_diff": 999,
        "distance_approach_diff": approach_diff,
        "distance_approach_digit": approach_digit,
        "restart_digit_diff": 999,
        "player_x": 100.0,
        "player_y": 149.0,
    }


def test_stage2_preclimb_requires_two_digit_hits_then_latches_up(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"diff": 0}
    def features_without_enemy(*_args):
        probes = stage2_approach_features(module, reading["diff"])
        probes["stage2_man_x"] = None
        return probes

    monkeypatch.setattr(module, "screenshot_features", features_without_enemy)
    state_path = tmp_path / "state.json"
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("stage2_preclimb") is not True
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert any(action.get("keys") == ["Shift_L"] for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)

    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    assert actions[0]["type"] == "key" and actions[0]["keys"] == ["Return"]
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any(action.get("keys") == ["Shift_L"] for action in actions)
    assert not any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    # Pre-climb must not keep crossing enemies toward the right edge.  Doing so
    # makes the moving toilet arrive before the vertical band is ready.
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)

    reading["diff"] = 999
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    assert actions[0]["type"] == "tap_seq"
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)


def test_stage2_preclimb_initial_digit5_does_not_lock(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"digit": 5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, 0, reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    assert state.get("stage2_preclimb_position_locked") is not True
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)

    reading["digit"] = 3
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb_position_locked"] is True
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)


def test_stage2_preclimb_rejects_a_digit_without_clear_bitmap_vote(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, 0, None),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    # A low best Hamming distance alone is not enough: when the runner-up is
    # too close, _select_approach_digit deliberately exposes digit=None and
    # the irreversible pre-climb latch must not consume that ambiguous vote.
    assert state.get("stage2_preclimb") is not True
    assert state.get("stage2_preclimb_hits") == 0
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)


def test_stage2_preclimb_digit4_window_closes_on_recognized_digit3(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"digit": 4}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, 0, reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    assert state["stage2_preclimb_digit4_seen"] is True
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)

    # Correct-font production captures match digit 3 exactly after digit 4;
    # unlike the legacy missing-glyph font, that recognition is reliable and
    # is the normal 399cm cutoff.
    reading["digit"] = 3
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)


def test_stage2_preclimb_digit3_cutoff_stays_latched_through_probe_loss(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"digit": 4}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, 0, reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    reading["digit"] = 3
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb_position_locked"] is True
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)

    # Live captures repeatedly lose the small red digit cell in the 2xx range.
    # That corruption must not reopen the rightward enemy-crossing window after
    # the reliable digit-3 cutoff has already closed it.
    reading["digit"] = None
    actions, state = module.decide({"ts": 1000.9, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb_position_locked"] is True
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)


def test_stage2_preclimb_missing_digits_close_window_only_after_sustained_loss(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"digit": 4}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, 0, reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    reading["digit"] = None
    for tick in range(1, module.STAGE2_PRECLIMB_DIGIT4_MISSING_LOCK_TICKS):
        actions, state = module.decide(
            {"ts": 1000.3 + tick * 0.3, "screenshot": "unused.png"}, state_path=state_path)
        assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)
    actions, state = module.decide({"ts": 1004.0, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)


def test_stage2_preclimb_red_enemy_joins_crossing_only_inside_window():
    module = load_brain_module()
    probes = {"stage2_red_walker_x": 100.0}
    assert module.stage2_avoidance_target(probes, 10.0) is None
    assert module.stage2_avoidance_target(
        probes, 10.0, preclimb_window=True) == pytest.approx(145.0)
    probes["stage2_red_walker_x"] = 240.0
    assert module.stage2_avoidance_target(probes, 10.0, preclimb_window=True) is None


def test_stage2_preclimb_red_type_split_uses_walker_and_car_distances():
    module = load_brain_module()
    probes = {"stage2_red_walker_x": 200.0}
    assert module.stage2_avoidance_target(probes, 10.0, preclimb_window=True) is None
    probes = {"stage2_red_car_x": 200.0}
    assert module.stage2_avoidance_target(
        probes, 10.0, preclimb_window=True) == pytest.approx(245.0)
    probes = {"stage2_red_walker_x": 100.0, "stage2_red_car_x": 240.0}
    assert module.stage2_avoidance_target(
        probes, 10.0, preclimb_window=True) == pytest.approx(145.0)


def test_stage2_preclimb_crosses_typed_high_lane_enemies_only_when_enabled():
    module = load_brain_module()
    probes = {
        "stage2_man_x": 100.0,
        "stage2_man_y": 95.0,
        "stage2_car_x": 180.0,
        "stage2_car_y": 93.0,
    }
    assert module.stage2_avoidance_target(probes, 10.0) is None
    assert module.stage2_avoidance_target(
        probes, 10.0, preclimb_window=True) == pytest.approx(225.0)
    probes["stage2_man_x"] = 150.0
    probes["stage2_car_x"] = 240.0
    assert module.stage2_avoidance_target(probes, 10.0, preclimb_window=True) is None


def test_stage2_preclimb_crosses_typeless_red_high_lane_enemy(tmp_path, monkeypatch):
    module = load_brain_module()

    def features():
        value = stage2_approach_features(module, 0, 4)
        value["player_x"] = 10.0
        value["stage2_man_x"] = None
        value["stage2_man_y"] = None
        value["stage2_red_walker_x"] = 100.0
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)


def test_stage2_preclimb_crossing_is_capped_inside_return_window(tmp_path, monkeypatch):
    module = load_brain_module()

    def features():
        value = stage2_approach_features(module, 0, 4)
        value["player_x"] = 140.0
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_preclimb"] is True
    # The raw enemy clear target is x=145, but the pre-climb cap is x=125.
    # From x=140 the runner must therefore already head back left.
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)


def test_stage2_single_approach_digit_flash_does_not_switch_vertical_stream(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"diff": 0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_approach_features(module, reading["diff"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    reading["diff"] = 999
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("stage2_preclimb") is not True
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)



def test_stage2_approach_digit_requires_margin_over_runner_up():
    module = load_brain_module()
    assert module._select_approach_digit([
        (5, 60), (4, 200), (3, 75)
    ]) == (None, 60)
    assert module._select_approach_digit([
        (5, 60), (4, 200), (3, 76)
    ]) == (5, 60)
    legacy_3_vs_5 = sum(
        bin(left ^ right).count("1")
        for left, right in zip(module.DIGIT3_ROWS, module.DIGIT5_ROWS)
    )
    assert legacy_3_vs_5 == module.DISTANCE_FINISH_HAMMING_MAX

def test_red_approach_digit_bitmaps_are_separated_from_finish_digits(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    module = load_brain_module()
    rows_by_digit = (module.DIGIT5_ROWS, module.DIGIT4_ROWS, module.DIGIT3_ROWS)
    # 3 and 5 are close in this font, so the control must not trust a raw
    # post-4 digit as a countdown direction.  Exact bitmap recognition still
    # exposes the best digit so the monotonic 4-digit state machine can use it.
    for rows in rows_by_digit:
        for finish_rows in (module.DIGIT2_ROWS, module.DIGIT1_ROWS):
            diff = sum(
                bin(left ^ right).count("1")
                for left, right in zip(rows, finish_rows)
            )
            assert diff > module.DISTANCE_FINISH_HAMMING_MAX
    for expected_digit, rows in zip((5, 4, 3), rows_by_digit):
        shot = tmp_path / f"digit-{expected_digit}.png"
        Image.new("RGB", (1280, 720), (0, 0, 0)).save(shot)
        draw_digit_rows(shot, 238, 504, rows, (255, 0, 0))
        probes = module.screenshot_features(str(shot), {
            "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
        })
        assert probes["distance_approach_diff"] <= module.DISTANCE_FINISH_HAMMING_MAX
        assert probes["distance_approach_digit"] == expected_digit


def test_cjk_approach_digit_bitmaps_match_production_font_cell(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    module = load_brain_module()
    rows_by_digit = (
        (5, module.CJK_DIGIT5_ROWS),
        (4, module.CJK_DIGIT4_ROWS),
        (3, module.CJK_DIGIT3_ROWS),
    )
    for expected_digit, rows in rows_by_digit:
        shot = tmp_path / f"cjk-digit-{expected_digit}.png"
        Image.new("RGB", (1280, 720), (0, 0, 0)).save(shot)
        draw_digit_rows(shot, 350, 504, rows, (255, 0, 0))
        probes = module.screenshot_features(str(shot), {
            "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
        })
        assert probes["distance_approach_diff"] == 0
        assert probes["distance_approach_digit"] == expected_digit


def test_cjk_digit2_bitmap_matches_production_font_cell(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    module = load_brain_module()
    shot = tmp_path / "cjk-digit2.png"
    Image.new("RGB", (1280, 720), (0, 0, 0)).save(shot)
    draw_digit_rows(shot, 350, 504, module.CJK_DIGIT2_ROWS, (255, 0, 0))
    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
    })
    assert probes["distance_finish_diff"] == 0


def test_cjk_digit6_bitmap_matches_fitted_production_font_cell(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    module = load_brain_module()
    canvas = Image.new("RGB", (640, 420), (255, 255, 255))
    for yy, row in enumerate(module.CJK_DIGIT6_ROWS):
        for xx in range(16):
            if row & (1 << (15 - xx)):
                canvas.putpixel((78 + module.FITTED_DIGIT_X_SHIFT + module.CJK_DIGIT_X_SHIFT + xx, 384 + module.FITTED_DIGIT_Y_SHIFT + yy), (0, 0, 0))
    scale = min(960 / 640, 540 / 420)
    scaled = canvas.resize((round(640 * scale), round(420 * scale)), Image.Resampling.NEAREST)
    image = Image.new("RGB", (1280, 720), (255, 255, 255))
    image.paste(scaled, (round((960 - 640 * scale) / 2), 90))
    shot = tmp_path / "cjk-digit6-fitted.png"
    image.save(shot)
    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 540},
        "browser_fit_game_canvas": True,
    })
    # Fractional browser scaling and nearest-neighbor reconstruction move a
    # few dark core pixels even when the fixed cell itself is correct.
    assert probes["restart_digit_diff"] <= 32


def stage2_finish_features(module, toilet_x):
    return {
        "stage2_cyan": module.STAGE2_CYAN_MIN,
        "red_hud": module.RED_HUD_MIN,
        "stage1_toilet": 0,
        "stage2_toilet": module.STAGE2_TOILET_MIN,
        "stage2_toilet_x": toilet_x,
        "distance_finish_diff": 0,
        "distance_finish_digit2_diff": 999,
        "distance_approach_diff": 999,
        "restart_digit_diff": 999,
        "player_x": 10.0,
        "player_y": 100.0,
    }


def test_stage2_finish_waits_for_close_toilet_before_cancel(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"toilet_x": 260.0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_finish_features(module, reading["toilet_x"]),
    )
    state_path = tmp_path / "state.json"
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_finish"] is True
    assert any("space" in action.get("keys", []) for action in actions)
    assert any(action.get("keys") == ["Shift_L"] for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)

    reading["toilet_x"] = module.STAGE2_TOILET_CANCEL_X
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any(action.get("keys") == ["Shift_L"] for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert not any(action.get("keys") == ["Shift_L"] for action in actions)


def test_stage2_preclimb_preserves_close_toilet_cancel_contract(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"approach_diff": 0, "finish_diff": 999, "toilet_x": None}

    def features():
        value = stage2_finish_features(module, reading["toilet_x"])
        value["distance_finish_diff"] = reading["finish_diff"]
        value["distance_approach_diff"] = reading["approach_diff"]
        value["distance_approach_digit"] = 5
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)

    reading.update({"approach_diff": 999, "finish_diff": 0, "toilet_x": 260.0})
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_finish"] is True
    assert any("space" in action.get("keys", []) for action in actions)
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)

    reading["toilet_x"] = module.STAGE2_TOILET_CANCEL_X
    actions, state = module.decide({"ts": 1000.9, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_red_enemy_probe_uses_rightmost_sprite_component_and_ignores_player_emblem(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    module = load_brain_module()
    shot = blank_image(tmp_path / "red-enemies.png")
    image = Image.open(shot).convert("RGB")
    draw = ImageDraw.Draw(image)
    # Tiny separated red fragments match the runner's chest emblem scale and
    # must remain below the enemy component threshold.
    draw.rectangle((350, 200, 351, 201), fill=(255, 0, 0))
    draw.rectangle((354, 202, 355, 203), fill=(255, 0, 0))
    # Walker-sized and car-sized red regions are both enemy evidence.  The
    # probe intentionally keeps the rightmost one so a farther enemy is not
    # hidden by fragments of a nearer enemy.
    draw.rectangle((500, 210, 503, 214), fill=(255, 0, 0))
    draw.rectangle((700, 230, 709, 241), fill=(255, 0, 0))
    image.save(shot)

    probes = module.screenshot_features(str(shot))
    assert probes["stage2_red_enemy_x"] == pytest.approx(186.0)
    assert probes["stage2_red_walker_x"] == pytest.approx(86.0)
    assert probes["stage2_red_car_x"] == pytest.approx(186.0)


def test_red_enemy_type_split_groups_disconnected_car_body_fragments(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image, ImageDraw

    module = load_brain_module()
    shot = blank_image(tmp_path / "red-split-car.png")
    image = Image.open(shot).convert("RGB")
    draw = ImageDraw.Draw(image)
    # Individually both fragments are below the car threshold.  In the real
    # sprite they are dark-row-separated parts of one red-suited fast enemy,
    # so the type probe must classify their sprite-width total instead of each
    # connectivity component in isolation.
    draw.rectangle((700, 210, 739, 211), fill=(255, 0, 0))
    draw.rectangle((710, 230, 719, 232), fill=(255, 0, 0))
    image.save(shot)

    probes = module.screenshot_features(str(shot))
    assert probes["stage2_red_car_x"] is not None
    assert probes["stage2_red_walker_x"] is None


def test_stage2_finish_waits_for_ahead_enemy_then_uses_bounded_fallback(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"toilet_x": 249.0, "enemy_x": 40.0}

    def features():
        value = stage2_finish_features(module, reading["toilet_x"])
        value["stage2_red_enemy_x"] = reading["enemy_x"]
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_finish"] is True
    assert state.get("stage2_cancel_sent") is not True
    assert any("space" in action.get("keys", []) for action in actions)
    assert not any(action.get("type") == "key" and action.get("keys") == ["Return"] for action in actions)

    reading["toilet_x"] = module.STAGE2_TOILET_ENEMY_ASCEND_WAIT_X
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_descending_jump_can_wait_longer_for_enemy(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"toilet_x": 249.0, "player_y": 100.0}

    def features():
        value = stage2_finish_features(module, reading["toilet_x"])
        value["stage2_red_enemy_x"] = 40.0
        value["player_y"] = reading["player_y"]
        value["distance_approach_diff"] = 0
        value["distance_approach_digit"] = 5
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)

    reading["toilet_x"] = module.STAGE2_TOILET_ENEMY_ASCEND_WAIT_X - 1.0
    reading["player_y"] = 104.0
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_jump_descending"] is True
    assert state.get("stage2_cancel_sent") is not True
    assert any("space" in action.get("keys", []) for action in actions)

    reading["toilet_x"] = module.STAGE2_TOILET_ENEMY_DESCEND_WAIT_X
    reading["player_y"] = 108.0
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_cancel_never_restarts_jump_chain_when_threshold_recloses(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"toilet_x": 249.0, "player_y": 100.0}

    def features():
        value = stage2_finish_features(module, reading["toilet_x"])
        value["stage2_red_enemy_x"] = 40.0
        value["player_y"] = reading["player_y"]
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)

    reading["toilet_x"] = module.STAGE2_TOILET_ENEMY_ASCEND_WAIT_X
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)

    # This reproduces the congested-finish harness failure: one tick after the
    # cancel, the still-ahead enemy and descending-jump threshold make
    # toilet_close false again.  The cancellation itself must remain latched;
    # otherwise a fresh jump arc ignores the high-lane climb input.
    reading["toilet_x"] = module.STAGE2_TOILET_ENEMY_DESCEND_WAIT_X + 7.0
    reading["player_y"] = 108.0
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)

    reading["toilet_x"] = None
    actions, state = module.decide({"ts": 1000.9, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_enemy_already_behind_does_not_delay_cancel(tmp_path, monkeypatch):
    module = load_brain_module()

    def features():
        value = stage2_finish_features(module, 249.0)
        value["stage2_red_enemy_x"] = -40.0
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=tmp_path / "state.json")
    assert state["stage2_cancel_sent"] is True
    assert not any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_combined_bitmap_fragment_does_not_latch_at_500cm(tmp_path, monkeypatch):
    module = load_brain_module()

    def features():
        value = stage2_finish_features(module, None)
        # 4xx/blank red cells keep a digit-1 fragment inside the legacy finish
        # threshold, while digit 2 and the moving-toilet sprite are absent.
        value["distance_finish_diff"] = 32
        value["distance_finish_digit2_diff"] = 999
        value["stage2_toilet"] = 0
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=tmp_path / "state.json")
    assert state.get("stage2_finish") is not True
    assert any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_digit2_latches_without_toilet_sprite(tmp_path, monkeypatch):
    module = load_brain_module()

    def features():
        value = stage2_finish_features(module, None)
        value["distance_finish_digit2_diff"] = 0
        value["stage2_toilet"] = 0
        return value

    monkeypatch.setattr(module, "screenshot_features", lambda *_args: features())
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=tmp_path / "state.json")
    assert state["stage2_finish"] is True
    assert any("space" in action.get("keys", []) for action in actions)


def test_stage2_finish_probe_loss_has_bounded_fallback(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: stage2_finish_features(module, None),
    )
    state_path = tmp_path / "state.json"
    actions, _state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)
    actions, state = module.decide({"ts": 1001.9, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("stage2_cancel_sent") is not True
    actions, state = module.decide({"ts": 1003.7, "screenshot": "unused.png"}, state_path=state_path)
    assert state["stage2_cancel_sent"] is True
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)


def test_stage2_latch_survives_cyan_loss_until_restart(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"cyan": module.STAGE2_CYAN_MIN}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": reading["cyan"],
            "red_hud": 0,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": module.STAGE1_NORMAL_X,
            "player_y": 100.0,
        },
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    reading["cyan"] = 0
    actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("stage2_latched") is True
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)


def test_confirmed_fixed_ui_clears_stage2_attempt_latch_without_start_pose(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(61.0, 69.5, 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    saved = json.loads(state_path.read_text())
    saved.update({
        "stage2_latched": True,
        "stage2_preclimb": True,
        "stage2_preclimb_hits": 4,
        "stage2_finish": True,
    })
    state_path.write_text(json.dumps(saved))
    _actions, state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("prestart") is True
    assert state.get("stage2_latched") is not True
    assert state.get("stage2_preclimb") is not True
    assert state.get("stage2_preclimb_hits") is None
    assert state.get("stage2_finish") is not True


def test_digit2_bitmap_matches_viewport_coordinates(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    shot = tmp_path / "digit2.png"
    Image.new("RGB", (1280, 720), (0, 0, 0)).save(shot)
    draw_digit2(shot, 238, 504)
    module = load_brain_module()
    probes = module.screenshot_features(str(shot), {
        "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
    })
    assert probes["distance_finish_diff"] == 0


def test_digit2_bitmap_tolerates_one_pixel_horizontal_rounding(tmp_path):
    pytest.importorskip("PIL.Image")
    from PIL import Image

    module = load_brain_module()
    for shift in (-1, 1):
        shot = tmp_path / f"digit2-shift{shift}.png"
        Image.new("RGB", (1280, 720), (0, 0, 0)).save(shot)
        draw_digit2(shot, 238 + shift, 504)
        probes = module.screenshot_features(str(shot), {
            "browser_window": {"x": 0, "y": 90, "width": 960, "height": 440},
        })
        assert probes["distance_finish_diff"] <= module.DISTANCE_FINISH_HAMMING_MAX


def test_stage2_red_warning_waits_for_distance_280_window(tmp_path):
    module = load_brain_module()
    normal = stage2_image(tmp_path / "stage2.png")
    red = stage2_image(tmp_path / "stage2-red.png", red=True)
    red2 = stage2_image(tmp_path / "stage2-red-2.png", red=True)
    # The default 1280px probe canvas is centered at x=320,y=30.  In the
    # production-sized browser viewport the same cell is x=238,y=504.
    draw_digit2(red2, 320 + 78, 30 + 384)
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(normal)}, state)
    run_brain({"ts": 1000.5, "screenshot": str(normal)}, state)
    actions = run_brain({"ts": 1001.0, "screenshot": str(normal)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    # The 500cm warning appears before the moving stage-2 toilet activates at
    # 280cm.  Keep jump-locking while the first distance digit is still 5/4/3;
    # stopping there would leave the runner grounded and vulnerable.
    actions = run_brain({"ts": 1001.5, "screenshot": str(red)}, state)
    assert any("space" in action.get("keys", []) for action in actions)
    actions = run_brain({"ts": 1002.0, "screenshot": str(red2)}, state)
    # The moving toilet is still far away in this fixture, so the protected
    # jump chain remains active instead of starting a long grounded ceiling wait.
    assert any("space" in action.get("keys", []) for action in actions)
    assert any("Shift_L" in action.get("keys", []) for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    # If the sprite probe never becomes available, the short fallback still
    # bounds the wait before the moving toilet can leave the screen.
    actions = run_brain({"ts": 1005.7, "screenshot": str(red2)}, state)
    cancel = next(action for action in actions if action["type"] == "key")
    assert cancel["keys"] == ["Return"]
    up = next(action for action in actions if action["keys"] == list(module.UP_KEYS))
    assert up["background"] is True
    assert up["hold_ms"] == 8000
    assert not any("space" in action.get("keys", []) for action in actions)
    assert not any(action.get("keys") == ["Shift_L"] for action in actions)
    assert not any("Right" in action.get("keys", []) for action in actions)



def test_stage2_red_memory_resets_after_a_restart_gap(tmp_path):
    normal = stage2_image(tmp_path / "stage2.png")
    red2 = stage2_image(tmp_path / "stage2-red-2.png", red=True)
    draw_digit2(red2, 320 + 78, 30 + 384)
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(normal)}, state)
    run_brain({"ts": 1001.5, "screenshot": str(red2)}, state)
    # A death/restart returns to the same cyan stage but without the red HUD.
    # Once that absence is clearly longer than a transient bad frame, the old
    # finish latch must not carry into the new attempt.
    run_brain({"ts": 1002.0, "screenshot": str(normal)}, state)
    actions = run_brain({"ts": 1006.0, "screenshot": str(normal)}, state)
    assert any("space" in action.get("keys", []) for action in actions)

def test_stale_gap_restarts_stage_memory(tmp_path):
    module = load_brain_module()
    shot = stage2_image(tmp_path / "stage2.png")
    state = tmp_path / "state.json"
    run_brain({"ts": 1000.0, "screenshot": str(shot)}, state)
    run_brain({"ts": 1000.5, "screenshot": str(shot)}, state)
    actions = run_brain({"ts": 1030.0, "screenshot": str(shot)}, state)
    assert any(action["keys"] == ["space"] and action["hold_ms"] == module.SPACE_PULSE_HOLD_MS for action in actions)
    assert any(action["keys"] == ["Shift_L"] for action in actions)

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
    assert corner.enabled is True
    assert corner.manual_only is False
    text_game = next(item for item in load_catalog(live) if item.id == "text-game")
    assert "toire-go" not in text_game.games
    raw = tomllib.loads((ROOT / "config" / "docich.soren-live.toml").read_text(encoding="utf-8"))
    row = next(item for item in raw["corner_rotation"]["corners"] if item["id"] == "toire-go")
    assert row["enabled"] is True
    assert row["manual_only"] is False
    game = load_game(live, "toire-go")
    assert game.adapter == "browser"
    assert game.raw["browser"]["window_pattern"] == "トイレへGO"
    assert game.raw["browser"]["extra_args"] == ["--enable-unsafe-swiftshader"]
    assert game.raw["browser"]["prevent_game_key_scroll"] is True
    assert game.raw["browser"]["fit_game_canvas"] is True
    brain = load_brain_module()
    assert game.raw["browser"]["canvas_backing_size"] == [
        brain.GAME_CANVAS_WIDTH,
        brain.GAME_CANVAS_HEIGHT,
    ]
    assert game.raw["twitch"]["category_id"] == "2108886697"
    assert game.raw["twitch"]["category_name"] == "Toilet he Go 1+2"
    assert "トイレへGO" in game.raw["twitch"]["tags"]
    assert game.raw["lifecycle"]["require_round_boundary"] is False

def test_toire_go_preflight_accepts_installed_playwright_chromium(tmp_path, monkeypatch):
    live = load_global(ROOT, ROOT / "config" / "docich.soren-live.toml")
    game = load_game(live, "toire-go")
    binary = tmp_path / "browsers" / "chromium-1000" / "chrome-linux" / "chrome"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fake-browser")
    binary.chmod(0o755)
    monkeypatch.setattr("docich.procs.which", lambda _name: None)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "browsers"))

    validate_browser_preflight(game)

def test_stage1_finish_horizontal_correction_is_bounded_but_fast(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": 0,
            "red_hud": 0,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": 10.0,
            "player_y": 148.0,
        },
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "stage1_finish": True,
        "stage1_finish_since": 1000.0,
        "stage1_red_last_seen": 1009.0,
        "stage1_cancel_sent": True,
    }))
    actions, _state = module.decide(
        {"ts": 1010.1, "screenshot": "unused.png"}, state_path=state_path,
    )
    right = next(action for action in actions if action.get("keys") == list(module.RIGHT_KEYS))
    assert right["hold_ms"] == module.FINISH_HORIZONTAL_HOLD_MS
    assert right["background"] is True
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)


def test_stage1_finish_up_is_cancelled_when_redetected_outside_the_band(tmp_path, monkeypatch):
    """docich#8736 item10: 帯外再検出で進行中の UP をキャンセルする。"""
    module = load_brain_module()
    reading = {"player_x": 260.0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": 0,
            "red_hud": 0,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": reading["player_x"],
            "player_y": 148.0,
        },
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "stage1_finish": True,
        "stage1_finish_since": 1000.0,
        "stage1_red_last_seen": 1009.0,
        "stage1_cancel_sent": True,
    }))
    # 帯内: UP が発火する。この tick ではキャンセル済みなので Return は出ない。
    actions, _state = module.decide(
        {"ts": 1010.1, "screenshot": "unused.png"}, state_path=state_path,
    )
    assert any(action.get("keys") == list(module.UP_KEYS) for action in actions)
    assert not any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    # 帯外で再検出: 進行中の UP を止める Return が出て、UP は再発行されない。
    reading["player_x"] = 100.0
    actions, _state = module.decide(
        {"ts": 1010.2, "screenshot": "unused.png"}, state_path=state_path,
    )
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)


def test_stage1_finish_up_waits_only_for_horizontal_alignment(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": 0,
            "red_hud": 0,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": 260.0,
            "player_y": 148.0,
        },
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "stage1_finish": True,
        "stage1_finish_since": 1000.0,
        "stage1_red_last_seen": 1009.0,
    }))
    actions, _state = module.decide(
        {"ts": 1010.1, "screenshot": "unused.png"}, state_path=state_path,
    )
    up = next(action for action in actions if action.get("keys") == list(module.UP_KEYS))
    assert up["hold_ms"] == module.FINISH_UP_HOLD_MS


def _minimal_screen_probe(player_x=None, player_y=None):
    return {
        "stage2_cyan": 0,
        "red_hud": 0,
        "stage1_toilet": 0,
        "distance_finish_diff": 999,
        "distance_finish_digit2_diff": 999,
        "distance_approach_diff": 999,
        "distance_approach_digit": None,
        "restart_digit_diff": 999,
        "player_x": player_x,
        "player_y": player_y,
    }


def test_prestart_timeout_clears_cancel_timestamp(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module, "screenshot_features",
        lambda *_args: _minimal_screen_probe(player_x=61.0, player_y=69.5),
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "last_seen": 1020.5,
        "prestart": True,
        "prestart_since": 1000.0,
        "prestart_cancel_sent": True,
        "prestart_last_cancel": 1020.0,
    }))

    _actions, state = module.decide(
        {"ts": 1021.0, "screenshot": "unused.png"}, state_path=state_path,
    )

    assert state["prestart_released"] is True
    assert "prestart_last_cancel" not in state


def test_stage2_red_probe_loss_clears_all_attempt_latches(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module, "screenshot_features",
        lambda *_args: _minimal_screen_probe(player_x=10.0, player_y=148.0),
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "last_seen": 1010.0,
        "stage2_latched": True,
        "stage2_finish": True,
        "stage2_cancel_sent": True,
        "stage2_finish_since": 1000.0,
        "stage2_red_last_seen": 1005.0,
        "stage2_preclimb": True,
        "stage2_preclimb_hits": 2,
        "stage2_preclimb_digit4_seen": True,
        "stage2_preclimb_digit4_missing": 1,
        "stage2_preclimb_position_locked": True,
        "stage2_player_y_prev": 90.0,
        "stage2_jump_descending": True,
    }))

    _actions, state = module.decide(
        {"ts": 1010.0, "screenshot": "unused.png"}, state_path=state_path,
    )

    for key in module.STAGE2_ATTEMPT_STATE_KEYS:
        assert key not in state


def test_stage1_normal_play_clears_finish_auxiliary_latches(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module, "screenshot_features",
        lambda *_args: _minimal_screen_probe(player_x=10.0, player_y=148.0),
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "last_seen": 1009.75,
        "stage1_finish_up_fired": True,
        "stage1_x_missing_ticks": 2,
        "stage1_enemy_clear_ticks": 3,
    }))

    _actions, state = module.decide(
        {"ts": 1010.0, "screenshot": "unused.png"}, state_path=state_path,
    )

    for key in module.STAGE1_ATTEMPT_STATE_KEYS:
        assert key not in state

def _lane_probe(player_x=None, player_y=None, restart_digit_diff=999):
    return {
        "stage2_cyan": 0,
        "red_hud": 0,
        "stage1_toilet": 0,
        "distance_finish_diff": 999,
        "restart_digit_diff": restart_digit_diff,
        "player_x": player_x,
        "player_y": player_y,
    }


def test_confirmed_restart_first_descends_to_bottom_lane_before_jump(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5, "digit": 999}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 999.4, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 999.7, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    actions, _state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)
    assert not any("Shift_L" in action.get("keys", []) for action in actions)

    reading["y"] = 149.0
    actions, _state = module.decide({"ts": 1000.5, "screenshot": "unused.png"}, state_path=state_path)
    assert not any("space" in action.get("keys", []) for action in actions)
    actions, _state = module.decide({"ts": 1001.1, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)
    assert any("Shift_L" in action.get("keys", []) for action in actions)


def test_restart_lane_descent_ignores_single_bottom_probe_flash(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5, "digit": 999}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 999.2, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 999.5, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    reading["y"] = 149.0
    actions, _state = module.decide({"ts": 1000.4, "screenshot": "unused.png"}, state_path=state_path)
    assert not any("space" in action.get("keys", []) for action in actions)
    reading["y"] = 60.0
    actions, _state = module.decide({"ts": 1001.2, "screenshot": "unused.png"}, state_path=state_path)
    assert not any("space" in action.get("keys", []) for action in actions)
    reading["y"] = 149.0
    actions, _state = module.decide({"ts": 1001.4, "screenshot": "unused.png"}, state_path=state_path)
    assert not any("space" in action.get("keys", []) for action in actions)
    actions, _state = module.decide({"ts": 1001.7, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)


def test_restart_lane_descent_has_bounded_missing_probe_fallback(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 999.2, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 999.5, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": None, "y": None})
    actions, _state = module.decide({"ts": 1000.5, "screenshot": "unused.png"}, state_path=state_path)
    assert not any("space" in action.get("keys", []) for action in actions)
    actions, _state = module.decide({"ts": 1005.1, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)


def test_gameplay_start_pose_restarts_lane_init_when_digit6_never_left(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 10.0, "y": 60.0, "digit": 0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    # First attempt: enter and leave lane-init while the distance is still 6xxx.
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    reading["y"] = 149.0
    module.decide({"ts": 1000.5, "screenshot": "unused.png"}, state_path=state_path)
    actions, _state = module.decide({"ts": 1001.1, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)

    # Death and the fixed UI pose occur before the leading digit ever changes
    # away from 6.  The old digit rising-edge contract therefore cannot detect
    # the next attempt by itself.
    reading.update({"x": 61.0, "y": 69.5})
    module.decide({"ts": 1001.4, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1001.7, "screenshot": "unused.png"}, state_path=state_path)

    # The first live x=10,y=60 frame is the restart edge even when digit6 is
    # still continuously readable from the previous attempt.
    reading.update({"x": 10.0, "y": 60.0})
    actions, state = module.decide({"ts": 1002.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("lane_init_active") is True
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_lane_init_cancel_is_repeated_against_recognition_gap_streams(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 999.4, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 999.7, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    actions, _state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    actions, _state = module.decide({"ts": 1000.4, "screenshot": "unused.png"}, state_path=state_path)
    assert not any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    actions, _state = module.decide({"ts": 1000.8, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)


def test_persistent_opening_pose_suppresses_movement_until_digit6(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5, "digit": 999}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], reading["digit"]),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, _state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)
    assert not any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)

    reading.update({"x": 10.0, "y": 60.0, "digit": 0})
    actions, _state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_transient_opening_pose_does_not_cancel_gameplay(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    actions, _state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    # The first fixed-pose reading is ambiguous with a transient jump pose.
    # It suppresses a fresh stream but neither cancels nor latches prestart.
    assert not any("space" in action.get("keys", []) for action in actions)
    assert not any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    reading.update({"x": 10.0, "y": 148.0})
    actions, _state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    # The short grace covers the rendering lag before a fresh attempt's leading
    # digit becomes readable.  Once it expires, a transient pose releases again.
    assert not any("space" in action.get("keys", []) for action in actions)
    actions, _state = module.decide({"ts": 1002.1, "screenshot": "unused.png"}, state_path=state_path)
    assert any("space" in action.get("keys", []) for action in actions)

def test_finish_horizontal_window_does_not_pull_back_into_boss():
    module = load_brain_module()
    airborne_inside_window = module.finish_approach_actions(270.0, 120.0)
    assert not any(action.get("keys") in (list(module.RIGHT_KEYS), list(module.LEFT_KEYS)) for action in airborne_inside_window)
    airborne_far_right = module.finish_approach_actions(290.0, 120.0)
    assert any(action.get("keys") == list(module.LEFT_KEYS) for action in airborne_far_right)

def test_start_pose_does_not_reenter_lane_init_during_ordinary_jump_arc(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    reading["y"] = 149.0
    module.decide({"ts": 1001.1, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1001.7, "screenshot": "unused.png"}, state_path=state_path)
    # An ordinary jump from x=10 can pass through y=60 again.  Without a new
    # confirmed fixed-UI phase this must remain normal gameplay, not lane init.
    reading["y"] = 60.0
    actions, state = module.decide({"ts": 1002.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("lane_init_active") is not True
    assert any("space" in action.get("keys", []) for action in actions)
    assert not any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)


def test_long_fixed_ui_keeps_restart_arm_until_gameplay(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    # Keep the fixed UI visible beyond the twenty-second prestart fallback.
    # Each sighting refreshes the restart arm, so the slow transition still
    # receives lane-init when the first live x=10,y=60 frame finally appears.
    for tick in range(24):
        module.decide({"ts": 975.0 + tick, "screenshot": "unused.png"}, state_path=state_path)
    saved = json.loads(state_path.read_text())
    saved["stage2_latched"] = True
    state_path.write_text(json.dumps(saved))
    reading.update({"x": 10.0, "y": 60.0})
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("lane_init_active") is True
    assert state.get("stage2_latched") is not True
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)


def test_expired_restart_arm_does_not_reenter_lane_init(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(10.0, 60.0, 999),
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "last_seen": 999.9,
        "restart_armed": True,
        "restart_armed_since": 980.0,
    }))
    actions, state = module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("lane_init_active") is not True
    assert state.get("restart_armed") is not True
    assert any("space" in action.get("keys", []) for action in actions)


def test_finish_horizontal_uses_the_whole_protected_jump_arc():
    module = load_brain_module()
    airborne_mid_descent = module.finish_approach_actions(180.0, 120.0)
    assert any(action.get("keys") == list(module.RIGHT_KEYS) for action in airborne_mid_descent)
    near_ground_landing = module.finish_approach_actions(180.0, 148.0)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in near_ground_landing)


def test_gameplay_start_pose_clears_stale_finish_latches(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"x": 61.0, "y": 69.5}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(reading["x"], reading["y"], 999),
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({
        "schema": module.STATE_SCHEMA,
        "last_seen": 999.9,
        "stage1_finish": True,
        "stage1_cancel_sent": True,
        "stage1_finish_since": 990.0,
    }))
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    reading.update({"x": 10.0, "y": 60.0})
    actions, state = module.decide({"ts": 1000.6, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("lane_init_active") is True
    assert state.get("stage1_finish") is not True
    assert any(action.get("keys") == list(module.DOWN_KEYS) for action in actions)
    assert not any(action.get("keys") == list(module.UP_KEYS) for action in actions)


def test_stage1_finish_horizontal_waits_for_jump_inside_boss_approach(tmp_path, monkeypatch):
    module = load_brain_module()
    reading = {"player_x": 180.0, "player_y": 148.0}
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: {
            "stage2_cyan": 0,
            "red_hud": 8,
            "stage1_toilet": 0,
            "distance_finish_diff": 999,
            "restart_digit_diff": 999,
            "player_x": reading["player_x"],
            "player_y": reading["player_y"],
        },
    )
    state = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state)
    actions, _state = module.decide({"ts": 1010.1, "screenshot": "unused.png"}, state_path=state)
    assert any("space" in action.get("keys", []) for action in actions)
    assert not any(action.get("keys") == list(module.RIGHT_KEYS) for action in actions)

    reading["player_y"] = 100.0
    actions, _state = module.decide({"ts": 1010.2, "screenshot": "unused.png"}, state_path=state)
    right = next(action for action in actions if action.get("keys") == list(module.RIGHT_KEYS))
    assert right["hold_ms"] == module.FINISH_APPROACH_HORIZONTAL_HOLD_MS


def test_persistent_opening_pose_repeatedly_cancels_late_streams(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(61.0, 69.5, 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, _state = module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    actions, _state = module.decide({"ts": 1001.1, "screenshot": "unused.png"}, state_path=state_path)
    assert any(action["type"] == "key" and action["keys"] == ["Return"] for action in actions)
    assert not any("space" in action.get("keys", []) for action in actions)

def test_prestart_timeout_release_is_not_immediately_retriggered(tmp_path, monkeypatch):
    module = load_brain_module()
    monkeypatch.setattr(
        module,
        "screenshot_features",
        lambda *_args: _lane_probe(61.0, 69.5, 999),
    )
    state_path = tmp_path / "state.json"
    module.decide({"ts": 1000.0, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1000.3, "screenshot": "unused.png"}, state_path=state_path)
    module.decide({"ts": 1010.0, "screenshot": "unused.png"}, state_path=state_path)
    actions, state = module.decide({"ts": 1020.4, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("prestart_released") is True
    actions, state = module.decide({"ts": 1020.7, "screenshot": "unused.png"}, state_path=state_path)
    assert state.get("prestart") is not True
    assert any("space" in action.get("keys", []) for action in actions)
