"""基準線ポリシー (brains/ninvaders/policy.py) と CommandBrain アダプタの振る舞い。"""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.ninvaders import frame as F  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "ninvaders"


def _policy():
    spec = importlib.util.spec_from_file_location("nv_policy", ROOT / "brains" / "ninvaders" / "policy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = _policy()


def obs(**kw):
    base = {"tick": 0, "kind": "play", "player": [40, 22], "player_hit": False, "bombs": [],
            "missiles": [], "aliens": [[40, 8]], "barriers": [], "ufo": None,
            "score": 0, "level": 1, "lives": 3, "text": ""}
    base.update(kw)
    return base


def test_fires_when_no_missile_is_in_flight_and_led_lane_is_aligned():
    # A level-1 55-alien formation is led four columns to the right on the
    # first observed tick, so current column 36 is already the firing lane.
    assert "Space" in P.decide(obs(aliens=[[36, 8]] * 55), {})


def test_does_not_fire_while_own_missile_is_flying():
    assert "Space" not in P.decide(obs(missiles=[[40, 15]]), {})


def test_own_missile_above_the_cannon_is_never_dodged():
    # No aliens here: the led aim may legitimately reposition the cannon while
    # its own missile is in flight, so that independent behaviour must not
    # hide whether ``!`` itself is mistaken for an incoming bomb.
    keys = P.decide(obs(missiles=[[40, 20]], aliens=[]), {})
    assert "Left" not in keys and "Right" not in keys


def test_dodges_an_incoming_bomb_toward_a_safe_column():
    keys = P.decide(obs(bombs=[[40, 17]], aliens=[[40, 8]]), {})
    assert ("Left" in keys) != ("Right" in keys)


def test_dodge_goes_the_way_that_leaves_the_bomb_column():
    keys = P.decide(obs(player=[40, 22], bombs=[[39, 16], [40, 17]]), {})
    assert "Right" in keys  # both bombs sit at/left of the cannon: leave to the right


def test_far_or_distant_bombs_are_ignored():
    # Keep targeting out of this dodge-threshold assertion: an alien's led
    # future position may require movement even when no bomb does.  With no
    # alien left there is also no useful firing lane.
    assert P.decide(obs(bombs=[[70, 17]], aliens=[]), {}) == []
    assert P.decide(obs(bombs=[[40, 2]], aliens=[]), {}) == []  # ~24 ticks away


def test_no_fire_from_directly_under_a_barrier():
    keys = P.decide(obs(barriers=[[40, 17], [40, 18]]), {})
    assert "Space" not in keys


def test_aims_toward_the_target_alien():
    keys = P.decide(obs(player=[10, 22], aliens=[[50, 8]]), {})
    assert "Right" in keys and "Left" not in keys


def test_full_formation_is_led_by_missile_flight_time():
    # Level 1 starts with 55 aliens.  Upstream moves that formation one column
    # every 7 timer ticks (0.14s), while a missile needs 0.56s to climb 14
    # rows: the aim point is therefore four columns ahead.
    assert P._lead_x(20, 8, 22, 1, 55, 1, 10, 40) == 24
    assert P._lead_x(20, 8, 22, -1, 55, 1, 10, 40) == 16


def test_edge_reversal_is_reflected_instead_of_clamped():
    # Real frames reach outer centres 1 and 76 exactly.  A level-1 missile
    # climbing 14 rows covers four formation columns; starting at either edge,
    # those four columns are all on the post-reversal path back inward.
    assert P._lead_x(70, 8, 22, 1, 55, 1, 40, 76) == 66
    assert P._lead_x(7, 8, 22, -1, 55, 1, 1, 37) == 11


def test_direction_tracking_uses_translation_inside_one_match():
    state = {}
    P._formation_direction([[10, 2], [13, 2], [16, 2]], state, 1, 0)
    assert P._formation_direction([[11, 2], [14, 2], [17, 2]], state, 1, 0) == 1
    assert P._formation_direction([[10, 2], [13, 2], [16, 2]], state, 1, 10) == -1


def test_direction_tracking_accepts_the_fastest_tick_translation():
    state = {}
    P._formation_direction([[20, 2], [23, 2], [26, 2]], state, 1, 0)
    assert P._formation_direction([[15, 2], [18, 2], [21, 2]], state, 1, 10) == -1


def test_missing_score_does_not_reset_direction_to_default_right():
    state = {}
    P._formation_direction([[20, 2], [23, 2], [26, 2]], state, 1, 100)
    assert P._formation_direction([[21, 2], [24, 2], [27, 2]], state, 1, 110) == 1
    assert P._formation_direction([[20, 2], [23, 2], [26, 2]], state, 1, 120) == -1
    assert P._formation_direction([[19, 2], [22, 2], [25, 2]], state, 1, None) == -1


def test_parser_edge_noise_does_not_create_a_zero_distance_lead():
    assert P._lead_x(10, 22, 22, 1, 55, 1, -1, 40) == 10
    assert P._lead_x(10, 22, 22, 1, 55, 1, 10, 80) == 10


def test_direction_tracking_continues_while_dodging():
    state = {}
    first = [[20, 2], [23, 2], [26, 2]]
    second = [[15, 2], [18, 2], [21, 2]]
    P.decide(obs(aliens=first), state)
    P.decide(obs(aliens=second, bombs=[[40, 17]]), state)
    assert state["alien_direction"] == -1


def test_currently_aligned_alien_is_not_enough_when_led_lane_moves():
    # One surviving alien moves much faster than a full formation.  Its
    # predicted arrival column is far to the right, so the cannon walks there
    # instead of wasting the single in-flight missile on the stale column.
    keys = P.decide(obs(player=[40, 22], aliens=[[40, 8]]), {})
    assert "Right" in keys and "Space" not in keys


def test_dodging_suppresses_fire_while_leaving_an_aligned_lane():
    keys = P.decide(obs(bombs=[[40, 17]], aliens=[[36, 8]] * 55), {})
    assert "Space" not in keys
    assert ("Left" in keys) != ("Right" in keys)


def test_upper_alien_in_an_occupied_lane_is_not_a_hittable_target():
    # With ten aliens the level-1 formation moves one column every three
    # upstream ticks.  From player column 18 the upper alien at (6, 6) is led
    # into column 17, while the lower blocker at (6, 8) is led only to column
    # 15.  The upper alien cannot be hit before the lower one, so the cannon
    # must keep walking toward the lower alien's lane instead of firing at the
    # unreachable upper row.  The far back row keeps the same formation speed
    # and edge-reflection bounds without using duplicate fixture positions.
    aliens = [[6, 6], [6, 8]] + [[x, 2] for x in (42, 45, 48, 51, 54, 57, 60, 63)]
    keys = P.decide(obs(player=[18, 22], aliens=aliens), {})
    assert "Left" in keys and "Space" not in keys


def test_led_target_can_already_be_aligned_when_current_alien_is_not():
    # Duplicated positions are unrealistic individually but keep the count at
    # the level-1 formation size, which determines the upstream movement period.
    keys = P.decide(obs(player=[40, 22], aliens=[[35, 8]] * 55), {})
    assert keys == ["Space"]


def test_exploding_cannon_sends_nothing():
    assert P.decide(obs(player=None, player_hit=True), {}) == []


def test_state_is_a_plain_dict_that_persists_between_ticks():
    state = {}
    P.decide(obs(), state)
    P.decide(obs(), state)
    assert state["ticks"] == 2


def test_real_frames_produce_only_valid_keys():
    for name in ("play_start", "play_missile"):
        view = F.obs_for_policy(F.parse((FIX / f"{name}.txt").read_text(encoding="utf-8")))
        keys = P.decide(view, {})
        assert set(keys) <= {"Left", "Right", "Space"}


def test_column_stage_is_inferred_from_bottom_up_survivor_count():
    parsed = P._column_suffixes(obs(aliens=[
        [10, 8], [10, 6], [10, 4],
        [20, 8],
    ]))
    assert parsed is not None
    counts, target_x_by_stage = parsed
    assert counts == (0, 0, 1, 0, 1, 0)
    assert target_x_by_stage[2] == {10}
    assert target_x_by_stage[4] == {20}


def test_bonus_planner_prefers_the_exact_6000_hit_over_a_larger_alien():
    # 5900 is 118 fifty-point units.  Only a remaining bottom blue alien
    # (2 units) reaches the exact 6000-point extra-life boundary; the red
    # alien is worth more immediately but skips the bonus.
    counts = (1, 0, 0, 0, 1, 0)
    assert P._bonus_stages(counts, 5900) == (0,)


def test_bonus_plan_can_reach_exact_6000_in_a_full_wave():
    counts = [10, 0, 0, 0, 0, 0]
    score = 0
    hit_exact = False
    shots = 0
    while sum(counts[:5]):
        stages = P._bonus_stages(tuple(counts), score)
        stage = next(s for s in stages if counts[s])
        score += P.BOTTOM_TO_TOP_VALUES[stage] * 50
        shots += 1
        hit_exact = hit_exact or score == 6000
        counts[stage] -= 1
        counts[stage + 1] += 1
    assert shots == 50
    assert hit_exact


def test_bonus_target_cache_does_not_pin_stale_columns_while_formation_moves():
    aliens = [[10, 8], [40, 8], [40, 6], [40, 4], [40, 2], [40, 0]]
    view = obs(aliens=aliens, score=5900)
    state = {}
    assert P._bonus_target_xs(view, state) == {40}
    moved = obs(aliens=[[x + 1, y] for x, y in aliens], score=5900)
    assert P._bonus_target_xs(moved, state) == {41}


def test_bonus_targeting_falls_back_when_a_lane_is_not_a_valid_suffix():
    assert P._column_suffixes(obs(aliens=[[10, 8]] * 6)) is None


def test_preferred_bonus_lane_overrides_the_nearest_alien_lane():
    original = P._lead_x
    P._lead_x = lambda x, *args: x
    try:
        move, aligned = P._aim(
            [[10, 8], [40, 8]], 11, 22, {}, 1, 0, preferred_xs={40}
        )
    finally:
        P._lead_x = original
    assert (move, aligned) == ("Right", False)
