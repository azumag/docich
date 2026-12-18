"""Observed-context and multi-frame production contracts for Issue #490."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from docich.actions import Action
from docich.adapters.base import Observation
from docich.agent.brains import NethackPolicyBrain
from docich.nethack_exploration import DIRECTIONS, NethackExplorer, visible_safe_step
from docich.nethack_observation import normalize_tty
from docich.nethack_policy import (
    NethackLayeredPolicy,
    PolicyDecision,
    rest_action_for_hold,
    step_out_of_hold,
    turn_ready,
)
from docich.nethack_progress import assert_production_safe


def frame(neighbors=None, *, message="", hp="16(16)", condition="", turn=12, depth=1):
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][40] = "@"
    for key, glyph in (neighbors or {}).items():
        dx, dy, _ = next(direction for direction in DIRECTIONS if direction[2] == key)
        grid[14 + dy][40 + dx] = glyph
    return "\n".join([
        message, *("".join(row) for row in grid),
        f"Dlvl:{depth} HP:{hp} Pw:2(2) AC:6 Xp:1",
        f"T:{turn} {condition}" if turn is not None else condition,
    ])


def brain():
    return NethackPolicyBrain(SimpleNamespace(), SimpleNamespace(
        name="nethack", adapter="cli", raw={"cli": {"cols": 80, "rows": 24}},
    ))


READY = {"phase": "ready", "active": {"game": "nethack"}, "operation": None, "request_id": None}


def act(agent, text, *, canonical=None):
    from unittest.mock import Mock, patch
    from docich.agent.loop import _run_iteration
    adapter = Mock()
    adapter.observe.return_value = Observation(
        game="nethack", title="NetHack", adapter="cli", ts=1.0, kind="text", text=text,
    )
    with patch("docich.agent.loop.read_canonical", return_value=canonical), patch("docich.agent.loop.shared_section", side_effect=lambda _, operation: operation()):
        count = _run_iteration(adapter, agent, 1500, state_dir="test-state" if canonical is not None else None)
    actions = [call.args[0] for call in adapter.act.call_args_list]
    assert count == len(actions)
    assert len(actions) <= 1
    # A held blocking prompt may get one safe answer: a single literal key, or
    # Escape (the cancel default for unknown/text prompts). Never a movement key.
    assert all(
        (action.type == "text" and len(action.text) == 1)
        or (action.type == "special" and action.key == "Escape")
        for action in actions
    )
    return [action.text if action.type == "text" else action.key for action in actions]


def test_reported_generation_252_diagonal_only_escape():
    # Attachment's public evidence: player (40,14), HP 4/16, adjacent ':' and
    # feline, with '#' only southeast. No production state/credentials needed.
    text = frame({"k": ":", "j": "f", "n": "#"}, hp="4(16)")
    obs = normalize_tty(text)
    assert obs.player == (40, 14)
    assert obs.visible_neighbors() == (" ", ":", " ", " ", " ", " ", "f", "#")
    agent = brain()
    assert act(agent, text) == ["n"]
    assert agent.last_decision.intent == "survival_emergency"
    assert agent.last_progress_decision.intent == "retreat_step"


@pytest.mark.parametrize("key", ["y", "u", "b", "n"])
@pytest.mark.parametrize("glyph", [".", "#", "<", ">"])
def test_each_diagonal_safe_terrain_is_available_to_policy_and_fallback(key, glyph):
    agent = brain()
    assert act(agent, frame({key: glyph})) == [key]
    assert agent.last_progress_decision.intent == "explore_step"
    assert act(brain(), frame({key: glyph, "k": "d"}, hp="4(16)")) == [key]


@pytest.mark.parametrize("key", [key for _dx, _dy, key in DIRECTIONS])
@pytest.mark.parametrize("glyph", ["d", "f", ":", "&", "'"])
def test_bump_is_last_resort_in_each_direction(key, glyph):
    agent = brain()
    assert act(agent, frame({key: glyph}, hp="4(16)")) == [key]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_cardinal_then_diagonal_escape_precede_bump_even_at_low_hp():
    agent = brain()
    assert act(agent, frame({"k": "d", "h": ".", "n": "#"}, hp="4(16)")) == ["h"]
    assert agent.last_progress_decision.intent == "retreat_step"
    assert act(brain(), frame({"k": "d", "n": "#"}, hp="4(16)")) == ["n"]


def test_feline_is_not_a_fountain():
    assert act(brain(), frame({"h": "f"}, hp="4(16)")) == ["h"]
    assert act(brain(), frame({"h": "{"}, hp="4(16)")) == ["."]


def test_a_floor_item_blocking_the_only_route_is_a_bounded_unblock_step():
    # Live 2026-12-02: the hero was boxed in by a boulder (west) and a potion
    # (east) with the corridor beyond the potion. No passable neighbor existed,
    # so the old fallback rested at full HP for the rest of the session.
    agent = brain()
    assert act(agent, frame({"h": "`", "l": "!"})) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def test_unblock_step_is_not_used_beside_a_visible_creature():
    agent = brain()
    assert act(agent, frame({"h": "`", "l": "!", "k": "d"})) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_unblock_step_assertion_requires_a_visible_item_target():
    observation = normalize_tty(frame({"h": "`", "l": "!"}))
    assert_production_safe(
        PolicyDecision("tactical", "unblock_step", "x", (Action(type="text", text="l"),)),
        observation,
    )
    with pytest.raises(RuntimeError):
        assert_production_safe(
            PolicyDecision("tactical", "unblock_step", "x", (Action(type="text", text="k"),)),
            observation,
        )


@pytest.mark.parametrize("glyph", ["+", "^", "!", "$", "}", "{", " ", "I", "0", "é"])
def test_terrain_planner_and_bump_never_target_unreviewed_glyphs(glyph):
    text = frame({"n": glyph, "k": "d"})
    assert NethackExplorer().plan_step(normalize_tty(text)) is None
    assert act(brain(), text) == ["k"]  # only actual visible creature is eligible


@pytest.mark.parametrize("condition", ["Sick", "FoodPois", "Ill", "Slime", "Strngl", "Stone", "TermIll"])
@pytest.mark.parametrize("hp", ["16(16)", "4(16)"])
def test_severe_status_dominates_movement_and_offers_the_reviewed_prayer(condition, hp):
    # A severe status dominates *movement*: no retreat/bump is built beside a
    # creature, and the only reviewed action is the prayer `#` (issue #759).
    text = frame({"k": "d", "n": "#"}, hp=hp, condition=condition)
    agent = brain()
    assert act(agent, text) == ["#"]
    assert agent.last_decision.intent == "status_recovery"
    assert agent.last_progress_decision.intent == "status_recovery"
    # Helpers also guard the observation even if a caller supplies a misleading
    # survival intent (the exact critical-HP masking regression): movement stays
    # blocked while the explicit wait is still available on a severe-free hold.
    obs = normalize_tty(text)
    fake = PolicyDecision("strategic", "survival_emergency", "test", requires_llm=True)
    assert step_out_of_hold(fake, obs, NethackExplorer()) is None
    rest = rest_action_for_hold(fake, normalize_tty(frame(hp=hp, condition="Fainting")))
    assert rest is not None
    assert rest.text == "."


@pytest.mark.parametrize("condition", ["Fainting", "Fainted", "Starved"])
@pytest.mark.parametrize("hp", ["16(16)", "4(16)"])
def test_starvation_dominates_the_intent_and_still_waits(condition, hp):
    # owner decision 2026-09-23: a complete frame may spend one `.` wait turn.
    # #2806: a food emergency probes the visible inventory first; with nothing
    # safe the reviewed wait turn resumes unchanged.
    text = frame({"k": "d", "n": "#"}, hp=hp, condition=condition)
    agent = brain()
    if act(agent, text) == ["i"]:
        assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, text) == ["."]
    assert agent.last_decision.intent == "food_emergency"
    assert agent.last_progress_decision.intent == "rest_turn"
    obs = normalize_tty(text)
    fake = PolicyDecision("strategic", "survival_emergency", "test", requires_llm=True)
    assert step_out_of_hold(fake, obs, NethackExplorer()) is None
    rest = rest_action_for_hold(fake, normalize_tty(frame(hp=hp, condition=condition)))
    assert rest is not None
    assert rest.text == "."


@pytest.mark.parametrize("hp", ["16(16)", "4(16)"])
def test_weak_spends_one_explicit_wait_turn_instead_of_freezing(hp):
    # 2026-09-23 nethack slot: the hero sat at `Weak` and sent 0 actions on
    # every iteration, so a turn-based game could never move. The reviewed
    # Weak tier of the food emergency now spends exactly one '.' wait turn;
    # movement and bump stay gated by gameplay_ready; every hunger tier now
    # waits instead of holding input-free (owner decision 2026-09-23).
    text = frame(hp=hp, condition="Weak")
    agent = brain()
    # #2806: a food emergency probes the visible inventory first; with nothing
    # safe the reviewed wait turn resumes unchanged.
    assert act(agent, text) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, text) == ["."]
    assert agent.last_decision.intent == "food_emergency"
    assert agent.last_progress_decision.intent == "rest_turn"


def test_weak_beside_a_visible_creature_still_spends_a_wait_turn():
    # Movement/bump stay gated while the food emergency holds, so the resolver
    # falls through to the explicit wait turn (owner decision 2026-09-23).
    text = frame({"k": "d"}, hp="16(16)", condition="Weak")
    agent = brain()
    assert act(agent, text) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, text) == ["."]
    assert agent.last_decision.intent == "food_emergency"
    assert agent.last_progress_decision.intent == "rest_turn"
    obs = normalize_tty(text)
    decision = PolicyDecision("strategic", "food_emergency", "test", requires_llm=True)
    assert rest_action_for_hold(decision, obs).text == "."


@pytest.mark.parametrize("condition", ["Blind", "Conf", "Stun", "Hallu"])
@pytest.mark.parametrize("hp", ["16(16)", "4(16)"])
def test_impairment_never_moves_or_bumps_but_may_wait(condition, hp):
    # movement_ready stays false (no move, no bump even beside a creature) ...
    assert act(brain(), frame({"k": "d", "n": "#"}, hp=hp, condition=condition)) == ["."]
    # ... and the wait turn is always available on a complete frame
    assert act(brain(), frame({"n": "#"}, hp=hp, condition=condition)) == ["."]


def test_hungry_explores_when_possible_and_waits_when_not():
    # #2806: a Hungry frame first probes the visible inventory; with nothing
    # safe to eat the reviewed terrain/wait behaviour resumes unchanged.
    agent = brain()
    assert act(agent, frame({"n": "#"}, condition="Hungry")) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, frame({"n": "#"}, condition="Hungry")) == ["n"]
    # ... otherwise one explicit wait turn instead of a permanent hold
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry")) == ["."]
    assert agent.last_progress_decision.intent == "rest_turn"


@pytest.mark.parametrize("message", [
    "Really quit? [yn] (n)", "Eat this corpse? [yn]", "In what direction?",
    "What do you want to drink?", "Call a potion:", "Unknown question?",
    "Choose an option [abc]", "Inventory (end)", "Inventory (1 of 2)",
    "Really attack the kitten? [yn] (n) y", "Really save? [yn] (n) n",
    "History: Really attack the kitten? [yn]", "Really attack? [ynq]",
    "Really attack the kitten? [yn] --More--",  # More cannot override a question
    "What do you want to drink? --More--", "Really attack the kitten?",
    "Remember Really save? [yn] (n)", "Really attack the kitten? [yn] (y)",
    "Really attack? [yn]" + " " * 80 + "y",
])
def test_unknown_dangerous_stale_or_malformed_prompts_are_fail_closed(message):
    text = frame({"n": "#", "h": "d"}, message=message, hp="4(16)")
    assert normalize_tty(text).prompt != "none"
    assert act(brain(), text) == []


@pytest.mark.parametrize("message", [
    "Would you like to inspect " + "this unusual object " * 5 + "before continuing?",
    "Really attack the " + "very " * 20 + "peaceful kitten? [yn] (n)",
    " " * 68 + "Really save? [yn] (n)",
])
@pytest.mark.parametrize("wrap", ["hard", "word", "joined"])
def test_wrapped_prompt_never_sends_diagonal_or_confirmation_n(message, wrap):
    import textwrap
    if wrap == "hard":
        message = "\n".join(message[i:i + 80] for i in range(0, len(message), 80))
    elif wrap == "word":
        message = "\n".join(textwrap.wrap(message, width=80))
    # Without the prompt guard, the only safe terrain would select 'n'. Save
    # is tested with an eligible canonical state, not masked by its owner gate.
    text = frame({"n": "#", "k": "d"}, message=message, hp="4(16)")
    assert normalize_tty(text).prompt == "unknown"
    # The unknown prompt yields no reviewed action; brain stays in sync with
    # base policy (no fallback keystroke). Neither diagonal nor 'n' is sent.
    assert act(brain(), text, canonical=READY) == []


def test_full_width_attack_with_continuation_never_authorizes_decline():
    message = "Really attack " + "x" * 55 + "? [yn] (n)"
    assert len(message) == 79
    text = frame({"n": "#"}, message=message + "\ny")
    assert normalize_tty(text).prompt == "unknown"
    assert act(brain(), text, canonical=READY) == []


def test_map_yes_no_glyphs_do_not_block_diagonal_progress():
    text = frame({"n": "#", "k": "d"}, hp="4(16)")
    lines = text.splitlines()
    lines[5] = " " * 20 + "|.[yn.|"
    text = "\n".join(lines)
    assert normalize_tty(text).prompt == "none"
    assert act(brain(), text) == ["n"]


@pytest.mark.parametrize("length", [60, 73, 78])
@pytest.mark.parametrize("map_row", ["-" * 80, "#" * 80, "dfyn" * 20, "[yn" * 26])
def test_long_normal_message_and_next_map_row_keep_progress(length, map_row):
    message = "You see " + "x" * (length - len("You see .")) + "."
    lines = frame({"n": "#", "k": "d"}, message=message, hp="4(16)").splitlines()
    lines[1] = map_row
    text = "\n".join(lines)
    assert normalize_tty(text).prompt == "none"
    assert act(brain(), text) == ["n"]


@pytest.mark.parametrize("message", ["Really", "Really save", "Really attack the kitten", "Would you like to inspect"])
def test_incomplete_question_stem_never_sends_map_or_decline_key(message):
    assert act(brain(), frame({"n": "#"}, message=message), canonical=READY) == []


def test_hard_wrapped_unknown_stem_never_sends_map_key():
    message = "An unusual object " + "x" * 62 + "\ncontinue?"
    assert act(brain(), frame({"n": "#"}, message=message), canonical=READY) == []


@pytest.mark.parametrize("message,intent", [
    ("Really attack? [yn]", "decline_attack"),
    ("Really attack the kitten? [yn] (n)", "decline_attack"),
    ("Really save? [yn] (n)", "decline_save"),
])
def test_reviewed_confirmation_is_declined_a_bounded_number_of_times_per_visible_frame(message, intent):
    agent = brain()
    text = frame({"n": "#"}, message=message)
    state = READY if intent == "decline_save" else None
    assert act(agent, text, canonical=state) == ["n"]
    assert agent.last_progress_decision.intent == intent
    for _ in range(3):
        assert act(agent, text, canonical=state) == ["n"]
        assert agent.last_progress_decision.intent == intent
    assert act(agent, text, canonical=state) == []
    assert agent.last_progress_decision.intent == "progress_blocked"
    # n on the subsequent map is now southeast, context checked independently.
    assert act(agent, frame({"n": "#"})) == ["n"]
    assert agent.last_progress_decision.intent == "explore_step"


def test_peaceful_attack_rejection_does_not_loop_bump_no_bump():
    agent = brain()
    occupied = {"h": "f", "k": "d"}
    assert act(agent, frame(occupied)) == ["k"]
    assert act(agent, frame(occupied, message="Really attack the dog? [yn] (n)")) == ["n"]
    assert act(agent, frame(occupied, message="Never mind.")) == ["h"]
    assert act(agent, frame(occupied, message="Really attack the cat? [yn] (n)")) == ["n"]
    # New messages/turns do not establish a peaceful creature is gone, so the
    # bounded contact retries stop and only a wait turn is sent (no bump loop).
    assert act(agent, frame(occupied, message="Never mind.", turn=13)) == ["."]
    assert agent.last_progress_decision.intent == "rest_turn"
    assert act(agent, frame({"h": "."}, turn=14)) == ["h"]


def test_rejected_diagonal_yields_to_another_route_then_bump():
    agent = brain()
    text = frame({"k": "d", "b": ".", "n": "#"}, hp="4(16)")
    assert act(agent, text) == ["b"]
    assert act(agent, text) == ["b"]  # allow one observation/actuation lag
    assert act(agent, text) == ["n"]
    assert act(agent, text) == ["n"]
    assert act(agent, text) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"
    assert act(agent, text) == ["k"]
    # bounded contact retries are exhausted: one explicit wait turn, no loop
    assert act(agent, text) == ["."]
    # New map/player/depth invalidates transient rejected edges.
    assert act(agent, frame({"k": "d", "b": ".", "n": "#"}, hp="4(16)", depth=2)) == ["b"]


def test_stationary_combat_is_progress_when_turns_advance():
    agent = brain()
    for turn in range(12, 32):
        assert act(agent, frame({"h": ":"}, turn=turn, message="You miss the newt.")) == ["h"]
        assert agent.last_progress_decision.intent == "bump_creature"


def test_more_page_preserves_pending_contact_until_attack_confirmation():
    agent = brain()
    assert act(agent, frame({"h": "f"})) == ["h"]
    assert act(agent, frame({"h": "f"}, message="A message --More--")) == [" "]
    assert act(agent, frame({"h": "f"}, message="Really attack the cat? [yn] (n)")) == ["n"]
    # the rejected edge stays blocked: only a wait turn, never a repeat bump
    assert act(agent, frame({"h": "f"})) == ["."]


def test_production_opens_an_adjacent_door_over_two_fresh_frames():
    agent = brain()
    door = (1, 41, 14)

    assert act(agent, frame({"l": "+"})) == ["o"]
    assert agent.last_progress_decision.intent == "open_door_start"

    prompt = frame({"l": "+"}, message="In what direction? [hykulnjb]")
    assert normalize_tty(prompt).prompt == "direction"
    assert act(agent, prompt) == ["l"]
    assert agent.last_progress_decision.intent == "open_door_direction"

    opened = frame({"l": "-"}, message="The door opens.", turn=13)
    assert act(agent, opened) == ["l"]
    assert door in agent.policy.explorer.opened_doors
    assert visible_safe_step(normalize_tty(opened), "l", agent.policy.explorer.opened_doors)


def test_unchanged_capture_after_open_door_waits_for_delayed_direction_prompt():
    agent = brain()
    closed = frame({"l": "+"})
    door = (1, 41, 14)
    assert act(agent, closed) == ["o"]

    for _ in range(4):
        assert act(agent, closed) == []
        assert agent.last_progress_decision.intent == "progress_blocked"
        assert door not in agent.policy.explorer.failed_doors
    assert "repeated unchanged captures" in agent.last_progress_decision.reason

    prompt = frame({"l": "+"}, message="In what direction?")
    assert act(agent, prompt) == ["l"]
    assert agent.last_progress_decision.intent == "open_door_direction"


def test_stale_closed_capture_after_direction_waits_for_fresh_door_result():
    agent = brain()
    closed = frame({"l": "+"})
    door = (1, 41, 14)
    assert act(agent, closed) == ["o"]
    prompt = frame({"l": "+"}, message="In what direction?")
    assert act(agent, prompt) == ["l"]

    # A delayed capture may briefly replay the gameplay frame from before 'o'.
    # Keep the result pending instead of poisoning this door as failed.
    assert act(agent, closed) == []
    assert agent.last_progress_decision.intent == "progress_blocked"
    assert door not in agent.policy.explorer.failed_doors
    assert agent.progress._door_result_pending is not None

    opened = frame({"l": "-"}, message="The door opens.", turn=13)
    assert act(agent, opened) == ["l"]
    assert door in agent.policy.explorer.opened_doors
    assert door not in agent.policy.explorer.failed_doors


def test_more_after_open_door_direction_is_resent_a_bounded_number_of_times_while_result_pending():
    agent = brain()
    closed = frame({"l": "+"})
    door = (1, 41, 14)
    assert act(agent, closed) == ["o"]
    prompt = frame({"l": "+"}, message="In what direction?")
    assert act(agent, prompt) == ["l"]

    more = frame({"l": "-"}, message="The door opens. --More--", turn=13)
    assert normalize_tty(more).prompt == "more"
    assert act(agent, more) == [" "]
    assert agent.progress._door_result_pending is not None
    for _ in range(3):
        assert act(agent, more) == [" "]
        assert agent.progress._door_result_pending is not None
    assert act(agent, more) == []
    assert agent.progress._door_result_pending is not None

    opened = frame({"l": "-"}, turn=13)
    assert act(agent, opened) == ["l"]
    assert door in agent.policy.explorer.opened_doors
    assert door not in agent.policy.explorer.failed_doors


def test_pending_door_more_prompt_is_resent_a_bounded_number_of_times():
    agent = brain()
    assert act(agent, frame({"l": "+"})) == ["o"]
    more = frame({"l": "+"}, message="A message appears. --More--")
    assert act(agent, more) == [" "]
    for _ in range(3):
        assert act(agent, more) == [" "]
    assert act(agent, more) == []
    assert agent.last_progress_decision.intent == "progress_blocked"

    prompt = frame({"l": "+"}, message="In what direction?")
    assert act(agent, prompt) == ["l"]


def test_locked_door_is_marked_failed_and_not_retried():
    agent = brain()
    door = (1, 41, 14)
    assert act(agent, frame({"l": "+"})) == ["o"]
    assert act(agent, frame({"l": "+"}, message="In what direction?")) == ["l"]

    locked = frame({"l": "+"}, message="The door is locked.", turn=13)
    assert "o" not in act(agent, locked)
    assert door in agent.policy.explorer.failed_doors
    assert "o" not in act(agent, frame({"l": "+"}, turn=14))


@pytest.mark.parametrize(("hp", "condition"), [
    ("8(16)", ""),
    ("4(16)", "Hungry"),
    ("4(16)", "Weak"),
    ("4(16)", "Fainting"),
])
def test_door_opening_is_available_at_low_hp_and_food_emergency(hp, condition):
    agent = brain()
    text = frame({"l": "+"}, hp=hp, condition=condition)
    # #2806: hunger tiers probe the visible inventory first (a critical-HP
    # frame decides survival_emergency instead and still opens directly); a
    # no-food probe leaves the reviewed door opening unchanged.
    keys = act(agent, text)
    if keys == ["i"]:
        assert act(agent, CORPSE_LISTING) == ["Escape"]
        keys = act(agent, text)
    assert keys == ["o"]
    assert agent.last_progress_decision.intent == "open_door_start"


@pytest.mark.parametrize(("condition", "extra"), [
    ("Sick", {}),
    ("Fainted", {}),
    ("Conf", {}),
    ("", {"k": "d"}),
])
def test_door_opening_is_blocked_by_severe_status_impairment_or_contact(condition, extra):
    agent = brain()
    neighbors = {"l": "+", **extra}
    actions = act(agent, frame(neighbors, condition=condition))
    assert "o" not in actions
    assert agent.last_progress_decision.intent != "open_door_start"


def test_unmatched_direction_prompt_after_open_is_left_unanswered():
    agent = brain()
    assert act(agent, frame({"l": "+"})) == ["o"]
    actions = act(agent, frame({"l": "+"}, message="In what direction do you want to attack?"))
    assert actions == []
    assert agent.last_progress_decision.intent == "progress_blocked"


@pytest.mark.parametrize("glyph", ["-", "|", "−"])
def test_open_door_glyph_is_passable_only_when_its_coordinate_was_verified(glyph):
    obs = normalize_tty(frame({"l": glyph}))
    door = (1, 41, 14)
    assert not visible_safe_step(obs, "l")
    assert visible_safe_step(obs, "l", {door})


@pytest.mark.parametrize("key", ["Fh", "h.", "y\n", ">", "<", "o", "e", "q", "s", "\x1b"])
def test_final_guard_rejects_macros_items_stairs_and_unreviewed_commands(key):
    obs = normalize_tty(frame({"h": "."}))
    with pytest.raises(RuntimeError):
        assert_production_safe(PolicyDecision("tactical", "retreat_step", "bad", (Action(type="text", text=key),)), obs)


def test_final_guard_rechecks_context_instead_of_trusting_policy_intent():
    move = PolicyDecision("midlevel", "explore_step", "bad", (Action(type="text", text="n"),))
    attack = replace(move, intent="bump_creature")
    rest = replace(move, intent="rest_turn", actions=(Action(type="text", text="."),))
    for decision, text in [
        (move, frame({"n": "#"}, message="Really quit? [yn]")),
        (move, frame({"n": "d"})), (move, frame({"n": "^"})),
        (move, frame({"n": "#"}, condition="Conf")),
        (attack, frame({"n": "."})), (attack, frame({"n": "I"})),
        # `.` is allowed on a complete frame even beside contact or with a
        # severe status (owner decision 2026-09-23) ...
        (move, frame({"n": "#"}, hp="0(16)")),
        (replace(move, intent="decline_attack"), frame({"n": "#"})),
        # ... but never where the key could answer a question
        (rest, frame({"n": "#"}, message="Really quit? [yn]")),
        (rest, frame(hp="0(16)")),
    ]:
        with pytest.raises(RuntimeError):
            assert_production_safe(decision, normalize_tty(text))
    # allowed: complete frames, whatever the status line says
    for text in (frame({"h": "f"}), frame(condition="Slime", hp="4(16)"),
                 frame(condition="Starved")):
        assert_production_safe(rest, normalize_tty(text))

def test_missing_status_does_not_make_stale_map_actionable():
    text = "\n @#\n   \n"
    assert act(brain(), text) == []


def test_no_turn_field_bounds_unchanged_terrain_and_combat():
    agent = brain()
    text = frame({"k": "d", "n": "#"}, hp="4(16)", turn=None)
    assert act(agent, text) == ["n"]
    assert act(agent, text) == ["n"]
    assert act(agent, text) == ["k"]
    assert act(agent, text) == ["k"]
    for _ in range(4):
        # without a turn counter the frame looks unchanged, so bounded bumps
        # stop here and only the explicit wait turn is sent
        assert act(agent, text) == ["."]
        assert agent.last_progress_decision.intent == "rest_turn"
    assert act(agent, frame({"k": "d", "n": "#"}, hp="4(16)", turn=None, depth=2)) == ["n"]


def test_agent_loop_sends_resolved_diagonal_then_declines_observed_attack():
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration

    agent = brain()
    adapter = Mock()
    frames = [
        frame({"k": "d", "n": "#"}, hp="4(16)"),
        frame({"k": "d", "n": "#"}, hp="4(16)", message="Really attack the dog? [yn] (n)"),
        frame({"k": "d", "n": "#"}, hp="4(16)", message="Really attack the dog? [yn] (n)"),
    ]
    adapter.observe.side_effect = [Observation(
        game="nethack", title="NetHack", adapter="cli", ts=float(i), kind="text", text=text,
    ) for i, text in enumerate([frames[0], frames[0], frames[1], frames[1], frames[2], frames[2]])]
    assert [_run_iteration(adapter, agent, 1500) for _ in frames] == [1, 1, 1]
    assert [call.args[0].text for call in adapter.act.call_args_list] == ["n", "n", "n"]


def test_candidate_sidecar_cannot_replace_resolved_actions():
    agent = brain()
    calls = []
    def candidate(*args):
        calls.append(args[-1])
        return {"actions": ["F", "y"]}
    agent.candidate_shadow.consider = candidate
    assert act(agent, frame({"k": "d", "n": "#"}, hp="4(16)")) == ["n"]
    assert [action.text for action in calls[0]] == ["n"]


def test_new_contract_suite_is_in_explicit_ci_list():
    from pathlib import Path
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/retro-corner-regressions.yml"
    assert "tests/test_nethack_progress.py" in workflow.read_text()


@pytest.mark.parametrize("condition", ["Stone", "TermIll"])
def test_real_tty_severe_condition_spelling_is_normalized(condition):
    text = frame({"n": "#"}, condition=condition, hp="4(16)")
    assert condition in normalize_tty(text).conditions
    agent = brain()
    assert act(agent, text) == ["#"]  # reviewed recovery action
    assert agent.last_decision.intent == "status_recovery"


@pytest.mark.parametrize("hp", ["4(16)", "8(16)", "16(16)"])
def test_hungry_at_any_hp_uses_terrain_then_bump_then_wait(hp):
    # #2806: a Hungry frame probes first (a critical-HP frame decides
    # survival_emergency instead); after a no-food probe the
    # terrain/bump/wait order resumes unchanged.
    for text, key in [(frame({"n": "#", "k": "d"}, hp=hp, condition="Hungry"), "n"),
                      (frame({"n": "#"}, hp=hp, condition="Hungry"), "n"),
                      (frame({"k": "d"}, hp=hp, condition="Hungry"), "k")]:
        agent = brain()
        if act(agent, text) == ["i"]:
            assert act(agent, CORPSE_LISTING) == ["Escape"]
        assert act(agent, text) == [key]
    # nothing left to move onto: one explicit wait turn (owner decision 2026-09-23)
    agent = brain()
    if act(agent, frame(hp=hp, condition="Hungry")) == ["i"]:
        assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, frame(hp=hp, condition="Hungry")) == ["."]
    rest = PolicyDecision("tactical", "rest_turn", "test", (Action(type="text", text="."),))
    # allowed on a complete frame ...
    assert_production_safe(rest, normalize_tty(frame(hp=hp, condition="Hungry")))
    # ... never where the key could answer a question
    with pytest.raises(RuntimeError):
        assert_production_safe(rest, normalize_tty(frame({"n": "#"}, message="Really quit? [yn]")))


def test_same_more_frame_is_resent_a_bounded_number_of_times_until_frame_changes():
    agent = brain()
    text = frame(message="You hit the newt. --More--", turn=None)
    assert act(agent, text) == [" "]
    for _ in range(3):
        assert act(agent, text) == [" "]
    for _ in range(3):
        assert act(agent, text) == []
        assert agent.last_progress_decision.intent == "progress_blocked"
    assert act(agent, frame(message="Another page --More--", turn=None)) == [" "]


def test_repeated_policy_hold_emits_one_bounded_stall_diagnostic(capsys):
    agent = brain()
    text = frame(message="Unknown question?")
    for _ in range(agent._STALL_HOLD_REPEAT_THRESHOLD + 5):
        assert act(agent, text) == []
    stderr = capsys.readouterr().err
    assert stderr.count("[nethack-stall]") == 1
    assert "stage=policy" in stderr
    assert "prompt=unknown" in stderr
    assert "resolved=prompt_decision" in stderr
    assert "Unknown question" not in stderr


def test_long_zero_action_streak_keeps_the_stall_reason_in_a_bounded_tail(capsys):
    """#2271: the once-per-fingerprint line scrolls out of the pane tail.

    A stalled run showed only ``0 件のアクション`` lines in the captured tail,
    so the hold reason was unrecoverable. The same bounded line is re-emitted
    on the streak bound while the frame itself keeps changing slightly.
    """
    agent = brain()
    for index in range(agent._STALL_HOLD_REEMIT_EVERY * 2 + 3):
        # A changing message keeps the fingerprint unstable, which used to
        # suppress the per-fingerprint diagnostic entirely.
        assert act(agent, frame(message=f"Unknown question {index}?")) == []
    stderr = capsys.readouterr().err
    assert stderr.count("[nethack-stall]") == 2
    assert "hold_streak=20" in stderr
    assert "hold_streak=40" in stderr
    assert "Unknown question" not in stderr
    # Producing an action clears the streak and re-arms the diagnostic.
    assert act(agent, frame(message="A message --More--")) == [" "]
    assert agent._hold_streak == 0


def test_repeated_startup_hold_is_diagnosed_without_gameplay_input(capsys):
    agent = NethackPolicyBrain(SimpleNamespace(), SimpleNamespace(
        name="nethack",
        adapter="cli",
        raw={
            "cli": {"cols": 80, "rows": 24},
            "nethack": {"startup": {"enabled": True}},
        },
    ))
    text = "Character creation help screen"
    for _ in range(agent._STALL_HOLD_REPEAT_THRESHOLD + 2):
        assert act(agent, text) == []
    stderr = capsys.readouterr().err
    assert stderr.count("[nethack-stall]") == 1
    assert "stage=startup" in stderr
    assert "prompt=none" in stderr
    assert "Character creation help screen" not in stderr


def observation(text):
    return Observation(game="nethack", title="NetHack", adapter="cli", ts=1.0, kind="text", text=text)


@pytest.mark.parametrize("fresh", [
    frame({"n": "#"}, message="Really quit? [yn]"),
    frame({"n": "d"}),  # the movement target became a creature
    frame({"n": "^"}),
    frame({"n": "#", "k": "d"}),  # another map cell changed
    frame({"n": "#"}, depth=2),
    frame({"n": "#"}, hp="8(16)"),
    frame({"n": "#"}, condition="Stone"),
    frame({"n": "#"}, condition="TermIll"),
    frame({"n": "#"}, condition="Conf"),
    frame({"n": "#"}, turn=13),
    frame({"n": "#"}).replace("@", " @"),  # player moved
    frame({"n": "#"}).replace("@", " "),
    frame({"n": "#"}, message="A different message."),
])
def test_loop_rejects_changed_context_before_act_without_spending_progress(fresh):
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = brain()
    planned = frame({"n": "#"})
    adapter = Mock()
    # Repeat rejected plans: they must never poison the direction budget.
    for _ in range(4):
        adapter.observe.side_effect = [observation(planned), observation(fresh)]
        assert _run_iteration(adapter, agent, 1500) == 0
        adapter.act.assert_not_called()
        assert agent.progress._pending is None
        assert agent.progress._answered_prompt is None
        assert agent.policy.explorer.blocked_steps == set()
    assert act(agent, planned) == ["n"]


@pytest.mark.parametrize("error_at", ["fresh", "act"])
def test_capture_or_transport_error_does_not_acknowledge_action(error_at):
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = brain()
    text = frame({"h": "d"})
    adapter = Mock()
    for _ in range(4):
        adapter.observe.side_effect = [observation(text), RuntimeError("capture")] if error_at == "fresh" else [observation(text), observation(text)]
        if error_at == "act":
            adapter.act.side_effect = RuntimeError("transport")
        with pytest.raises(RuntimeError):
            _run_iteration(adapter, agent, 1500)
        assert agent.progress._pending is None
        assert agent.policy.explorer.blocked_steps == set()
    assert act(agent, text) == ["h"]


@pytest.mark.parametrize("text", [
    frame(message="A message --More--"),
    frame({"h": "f"}, message="Really attack the cat? [yn] (n)"),
    frame(message="Really save? [yn] (n)"),
])
def test_rejected_prompt_action_does_not_spend_answer_budget(text):
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = brain()
    adapter = Mock()
    adapter.observe.side_effect = [observation(text), observation(frame({"n": "#"}))]
    assert _run_iteration(adapter, agent, 1500) == 0
    adapter.act.assert_not_called()
    assert agent.progress._answered_prompt is None
    assert act(agent, text, canonical=READY) in ([" "], ["n"])


def test_startup_answer_also_needs_fresh_frame_and_rejected_answer_is_retryable():
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = NethackPolicyBrain(SimpleNamespace(), SimpleNamespace(
        name="nethack", adapter="cli", raw={"nethack": {"startup": {"enabled": True}}},
    ))
    text = "Shall I pick a character for you? [yn]"
    adapter = Mock()
    adapter.observe.side_effect = [observation(text), observation("Really quit? [yn]")]
    assert _run_iteration(adapter, agent, 1500) == 0
    adapter.act.assert_not_called()
    assert agent.startup.actions == 0
    assert act(agent, text) == ["y"]
    assert agent.startup.actions == 1


def test_fresh_observe_validation_and_send_share_fence_lock(monkeypatch):
    from docich.agent import loop
    from docich.agent.fence import AgentFence
    agent = brain()
    text = frame({"n": "#"})
    events = []
    locked = False
    def section(state_dir, operation):
        nonlocal locked
        assert not locked
        locked = True
        events.append("lock")
        try:
            return operation()
        finally:
            events.append("unlock")
            locked = False
    def check(*args):
        events.append("fence")
    def observe():
        assert locked
        events.append("observe")
        return observation(text)
    def send(action):
        assert locked
        assert agent.progress._pending is None
        events.append("send")
    original = agent.validate_action
    def validate(action, fresh, **kwargs):
        assert locked
        events.append("validate")
        return original(action, fresh, **kwargs)
    monkeypatch.setattr(agent, "validate_action", validate)
    monkeypatch.setattr(loop, "shared_section", section)
    monkeypatch.setattr(loop, "_check_loop_fence", check)
    monkeypatch.setattr(loop, "read_canonical", lambda _: {})
    monkeypatch.setattr(loop, "resolve_fence", lambda *_: "run")
    fence = AgentFence(game="nethack", runtime_id="r", generation=1, lease_id="l")
    assert loop._run_iteration(SimpleNamespace(observe=observe, act=send), agent, 1500, fence=fence, state_dir="unused") == 1
    assert events == ["lock", "fence", "observe", "unlock", "fence", "lock", "fence", "observe", "fence", "validate", "send", "unlock"]
    assert agent.progress._pending is not None


def test_fence_loss_after_fresh_capture_prevents_send_and_ack(monkeypatch):
    from unittest.mock import Mock
    from docich.agent import loop
    from docich.agent.fence import AgentFence, FenceLost
    agent = brain()
    adapter = Mock()
    adapter.observe.return_value = observation(frame({"n": "#"}))
    monkeypatch.setattr(loop, "shared_section", lambda _, operation: operation())
    monkeypatch.setattr(loop, "read_canonical", lambda _: {})
    monkeypatch.setattr(loop, "resolve_fence", lambda *_: "run")
    monkeypatch.setattr(loop, "_check_loop_fence", Mock(side_effect=[None, None, None, FenceLost("changed")]))
    fence = AgentFence(game="nethack", runtime_id="r", generation=1, lease_id="l")
    with pytest.raises(FenceLost):
        loop._run_iteration(adapter, agent, 1500, fence=fence, state_dir="unused")
    adapter.act.assert_not_called()
    assert agent.progress._pending is None
    assert agent._action_plan is None


def test_decide_without_transport_does_not_spend_retries_or_create_pending():
    agent = brain()
    text = frame({"h": "d"})
    for _ in range(6):
        assert [a.text for a in agent.decide(observation(text))] == ["h"]
        assert agent.progress._pending is None
        assert agent.policy.explorer.blocked_steps == set()


@pytest.mark.parametrize("canonical", [
    None, {}, {"phase": "draining", "active": {"game": "nethack"}},
    {**READY, "phase": "recovery_required"},
    {**READY, "phase": "quiescing"},
    {**READY, "operation": "switch", "request_id": "boundary-owner"},
    {**READY, "active": {"game": "robots"}},
])
def test_save_decline_requires_confirmed_idle_boundary_ownership(canonical):
    agent = brain()
    text = frame(message="Really save? [yn] (n)")
    assert act(agent, text, canonical=canonical) == []
    assert agent.progress._answered_prompt is None
    # Rejecting an unsent n cannot suppress a later permitted answer.
    assert act(agent, text, canonical=READY) == ["n"]


def test_draining_save_prompt_is_left_for_coordinator_inside_same_lock(monkeypatch):
    from docich.agent import loop
    from docich.agent.fence import AgentFence
    agent = brain()
    text = frame(message="Really save? [yn] (n)")
    locked = False
    reads = []
    def section(_, operation):
        nonlocal locked
        locked = True
        try:
            return operation()
        finally:
            locked = False
    def canonical(_):
        reads.append(locked)
        return {**READY, "phase": "draining", "operation": "stop", "request_id": "boundary-owner"} if locked else READY
    def send(action):
        pytest.fail("agent must not answer the coordinator's save prompt")
    monkeypatch.setattr(loop, "shared_section", section)
    monkeypatch.setattr(loop, "read_canonical", canonical)
    monkeypatch.setattr(loop, "resolve_fence", lambda *_: "run")
    monkeypatch.setattr(loop, "_check_loop_fence", lambda *_: None)
    fence = AgentFence(game="nethack", runtime_id="r", generation=1, lease_id="l")
    assert loop._run_iteration(SimpleNamespace(observe=lambda: observation(text), act=send), agent, 1500, fence=fence, state_dir="unused") == 0
    assert reads == [False, True]  # phase changed between planning and send
    assert agent.progress._answered_prompt is None
    assert agent.progress._pending is None


def test_unknown_and_severe_states_survive_candidate_public_replay():
    from docich.nethack_candidate_eval import parse_public_replay_request
    from docich.nethack_strategy import build_strategic_request
    for condition in ("Stone", "TermIll"):
        obs = normalize_tty(frame(message="Unknown question?", condition=condition))
        decision = NethackLayeredPolicy().decide(obs)
        request = build_strategic_request(obs, decision)
        _, replay, _ = parse_public_replay_request(request.to_dict())
        assert replay.prompt == "unknown"
        assert condition in replay.conditions


# --- message-window continuation evidence (owner decision 2026-09-23) ---------

WELCOME79 = "Konnichi wa docich, welcome to NetHack!  You are a lawful female human Samurai."


def test_full_width_message_without_continuation_row_is_not_a_wrap():
    # Production 2026-09-23: this 79-column banner (cols=80) classified as
    # `unknown`, so `.` was withheld forever and the hero never acted.
    from docich.nethack_observation import _message_may_wrap

    assert len(WELCOME79) == 79
    lines = [WELCOME79, "", "", "-----", "|d..|", ".@..|", "-----"]
    assert not _message_may_wrap(lines, 80)
    text = "\n".join([WELCOME79, "", "", "-----", "|d..|", ".@..|", "-----",
                      "Dlvl:1 HP:15(15) Pw:2(2) AC:4 Xp:1", "T:12"])
    obs = normalize_tty(text)
    assert obs.prompt == "none"
    assert obs.player is not None
    assert turn_ready(obs)


def test_full_width_message_with_continuation_row_stays_fail_closed():
    from docich.nethack_observation import _message_may_wrap

    lines = [WELCOME79, "and more text that would be a wrapped question [yn", "-----"]
    assert _message_may_wrap(lines, 80)
    text = "\n".join([lines[0], lines[1], "-----", "|d..|", ".@..|", "-----",
                      "Dlvl:1 HP:15(15) Pw:2(2) AC:4 Xp:1", "T:12"])
    obs = normalize_tty(text)
    assert obs.prompt == "unknown"
    assert not turn_ready(obs)
    assert act(brain(), text) == []


def test_full_width_banner_unlocks_the_explicit_wait_turn():
    # End-to-end: boxed-in hero behind a full-width banner still spends one
    # explicit wait turn instead of holding input-free (0 actions deadlock).
    # `#` is a passable corridor glyph, so walls here are `-`/`|` only.
    text = "\n".join([
        WELCOME79,
        "",
        "-------",
        "-|-@|-",
        "-------",
        "Dlvl:1 HP:15(15) Pw:2(2) AC:4 Xp:1",
        "T:12",
    ])
    agent = brain()
    assert act(agent, text) == ["."]
    assert agent.last_progress_decision.intent == "rest_turn"


def test_welcome_banner_with_more_on_next_row_is_advanced():
    # Production 2026-09-28 gen427 frame: the 79-column banner pushes
    # `--More--` alone onto row one. It was classified as a wrapped question,
    # the brain sent 0 actions for 10 minutes and the corner ended `stalled`.
    text = "\n".join([
        WELCOME79,
        "--More--",
        *[""] * 9,
        "                      ---------",
        "                      |!......|",
        "                      |d@.....|",
        "                      |.......+",
        "                      ---------",
        *[""] * 6,
        "[Docich the Hatamoto           ] St:16 Dx:14 Co:18 In:11 Wi:9 Ch:7 Lawful",
        "Dlvl:1 $:0 HP:15(15) Pw:2(2) AC:4 Xp:1",
    ])
    assert normalize_tty(text).prompt == "more"
    assert act(brain(), text) == [" "]


def _obs(text):
    return Observation(game="nethack", title="NetHack", adapter="cli", ts=1.0, kind="text", text=text)


def _far_change(text):
    """Change only a distant map cell (row 3), leaving status/HP/player intact."""
    lines = text.split("\n")
    row = lines[4]  # lines[0] is the message; map row 3 is lines[4]
    lines[4] = "." + row[1:]
    return "\n".join(lines)


def _send(agent, text, expected):
    actions = agent.decide(_obs(text))
    assert [a.text for a in actions] == expected
    if actions:
        assert agent.validate_action(actions[0], _obs(text)) is True
        agent.action_sent(actions[0])


def _getlin(typed):
    return frame(hp="4(16)", condition="Sick", message="#" + ((" " + typed) if typed else ""))


def test_production_prayer_recovery_types_the_command_and_confirms():
    # The real NetHack 5.0.0 TTY sequence: '#' opens the extended-command getlin
    # (top line is just "#"), `pray` + Enter asks "Are you sure you want to
    # pray? [yn] (n)", and 'y' completes the prayer.
    agent = brain()
    assert act(agent, frame(hp="4(16)", condition="Sick")) == ["#"]
    assert agent.last_progress_decision.intent == "status_recovery"

    typed = ""
    for expected in ["p", "r", "a", "y", "\n"]:
        getlin = _getlin(typed)
        assert normalize_tty(getlin).prompt == "none"
        assert act(agent, getlin) == [expected]
        assert agent.last_progress_decision.intent == "status_recovery"
        typed += expected if expected != "\n" else ""

    confirm = frame(hp="4(16)", condition="Sick", message="Are you sure you want to pray? [yn] (n)")
    assert normalize_tty(confirm).prompt == "yes_no"
    assert act(agent, confirm) == ["y"]
    assert agent.last_progress_decision.intent == "status_recovery"


def test_prayer_recovery_abandons_a_frame_that_is_not_its_prompt():
    # A frame that is neither the getlin nor the confirmation abandons the
    # half-typed command instead of inventing keystrokes.
    agent = brain()
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])
    stray = frame(hp="4(16)", condition="Sick", message="You feel a strange sensation.")
    actions = agent.decide(_obs(stray))
    assert [a.text for a in actions] == []
    assert agent.last_progress_decision.intent == "progress_blocked"


def test_rejected_prayer_continuation_keeps_the_unsent_key():
    # A fresh capture that no longer matches the planned frame rejects the send.
    # The peeked continuation key must not be consumed, or replanning skips it.
    agent = brain()
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])

    getlin = _getlin("")
    planned = agent.decide(_obs(getlin))
    assert [a.text for a in planned] == ["p"]

    stale = frame(hp="4(16)", condition="Sick", message="#", turn=13)
    assert agent.validate_action(planned[0], _obs(stale)) is False
    agent.discard_action_plan()

    replanned = agent.decide(_obs(getlin))
    assert [a.text for a in replanned] == ["p"]  # not "r": the key was never sent


def test_prayer_budget_is_one_per_episode_and_survives_a_map_change():
    agent = brain()
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])
    typed = ""
    for expected in ["p", "r", "a", "y", "\n"]:
        _send(agent, _getlin(typed), [expected])
        typed += expected if expected != "\n" else ""
    _send(agent, frame(hp="4(16)", condition="Sick", message="Are you sure you want to pray? [yn] (n)"), ["y"])

    # The prayer did not cure the status: the one-per-episode budget holds even
    # though an unrelated map cell changed.
    held = agent.decide(_obs(_far_change(frame(hp="4(16)", condition="Sick"))))
    assert [a.text for a in held] == []
    assert agent.last_progress_decision.intent == "progress_blocked"

    # A severe-free frame ends the episode and re-arms the budget.
    agent.decide(_obs(frame(hp="4(16)", condition="")))
    resumed = agent.decide(_obs(frame(hp="4(16)", condition="FoodPois")))
    assert [a.text for a in resumed] == ["#"]


def test_prayer_recovery_is_withheld_in_gehennom():
    # Gehennom (deep levels) prayer cannot help and upsets the god, so the
    # severe status stays fail-closed there.
    agent = brain()
    actions = agent.decide(_obs(frame(hp="4(16)", condition="Sick", depth=25)))
    assert [a.text for a in actions] != ["#"]
    assert agent.last_decision.intent == "status_emergency"


def test_prayer_result_more_page_is_advanced_after_the_sequence():
    agent = brain()
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])
    typed = ""
    for expected in ["p", "r", "a", "y", "\n"]:
        _send(agent, _getlin(typed), [expected])
        typed += expected if expected != "\n" else ""
    _send(agent, frame(hp="4(16)", condition="Sick", message="Are you sure you want to pray? [yn] (n)"), ["y"])

    result = frame(hp="4(16)", condition="Sick", message="You begin praying to Thoth.  You finish your prayer.--More--")
    assert normalize_tty(result).prompt == "more"
    assert act(agent, result) == [" "]


def _complete_prayer(agent):
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])
    typed = ""
    for expected in ["p", "r", "a", "y", "\n"]:
        _send(agent, _getlin(typed), [expected])
        typed += expected if expected != "\n" else ""
    _send(agent, frame(hp="4(16)", condition="Sick", message="Are you sure you want to pray? [yn] (n)"), ["y"])


def test_prayer_budget_is_not_re_armed_by_an_incomplete_status_read():
    # A capture whose status block is missing (a pager, a partial frame) also
    # shows no condition.  That is not evidence the status improved, so the
    # budget must stay spent and the same Sick must not be prayed for again.
    agent = brain()
    _complete_prayer(agent)

    lines = frame(hp="4(16)", condition="Sick").split("\n")
    incomplete = "\n".join(lines[:-2])  # drop both status rows
    assert normalize_tty(incomplete).conditions == ()
    assert turn_ready(normalize_tty(incomplete)) is False
    agent.decide(_obs(incomplete))

    held = agent.decide(_obs(frame(hp="4(16)", condition="Sick")))
    assert [a.text for a in held] == []
    assert agent.last_progress_decision.intent == "progress_blocked"


def test_prayer_continuation_survives_a_map_difference():
    # A rejected fresh capture can carry a changed map; the half-typed extended
    # command must not be abandoned just because the scene changed.
    agent = brain()
    _send(agent, frame(hp="4(16)", condition="Sick"), ["#"])

    getlin = _getlin("")
    planned = agent.decide(_obs(getlin))
    assert [a.text for a in planned] == ["p"]

    stale = _far_change(getlin)
    assert agent.validate_action(planned[0], _obs(stale)) is False
    agent.discard_action_plan()

    replanned = agent.decide(_obs(_far_change(getlin)))
    assert [a.text for a in replanned] == ["p"]


def test_dust_engraving_message_no_longer_freezes_the_agent():
    """#2271 production run 2026-10-23 01:02 JST (608 s, finish_reason stalled).

    The resumed game reprinted ``Something is written here in the dust. You
    read: "?d acra ??m".``. The blanket "contains ?" rule classified it as a
    blocking question, so every cycle resolved to ``prompt_decision`` with no
    action (production trace: repeated_hold=300, hold_streak=300). It is prose:
    the agent must resume acting.
    """
    agent = brain()
    text = frame(message='Something is written here in the dust. You read: "?d acra ??m".')
    assert act(agent, text) in (["h"], ["j"], ["k"], ["l"], ["y"], ["u"], ["b"], ["n"], ["."])
    assert agent.last_progress_decision.intent in {
        "explore_step", "retreat_step", "rest_turn", "bump_creature",
    }


@pytest.mark.parametrize("message", [
    "Really save? [yn] (n)",
    "Really attack the kitten? [yn] (n)",
    "What do you want to eat? [a-z or ?*]",
    'Something is written here in the dust. You read: "?d acra ??m". [yn]',
])
def test_a_real_prompt_still_never_becomes_gameplay_after_the_prose_fix(message):
    """The prose fix must not turn a real prompt into an exploration move."""
    agent = brain()
    act(agent, frame(message=message))
    assert agent.last_progress_decision.intent not in {
        "explore_step", "retreat_step", "rest_turn", "bump_creature",
    }


@pytest.mark.parametrize("text", [
    frame(message="A message --More--"),
    frame({"h": "f"}, message="Really attack the cat? [yn] (n)"),
])
def test_unchanged_answered_prompt_is_resent_a_bounded_number_of_times(text):
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = brain()
    adapter = Mock()
    adapter.observe.return_value = observation(text)
    sent_counts = [_run_iteration(adapter, agent, 1500) for _ in range(6)]
    # One original answer plus MAX_ANSWERED_PROMPT_RESENDS identical re-sends,
    # then the resolver holds and the stall guard becomes the backstop.
    assert sent_counts == [1] * (1 + 3) + [0] * 2
    keys = [call.args[0].text for call in adapter.act.call_args_list]
    assert keys == [keys[0]] * 4
    assert keys[0] in {" ", "n"}
    assert agent.last_progress_decision.intent == "progress_blocked"
    assert "re-sent 3 times" in agent.last_progress_decision.reason


def test_changed_frame_resets_answered_prompt_resend_budget():
    from unittest.mock import Mock
    from docich.agent.loop import _run_iteration
    agent = brain()
    more = frame(message="A message --More--")
    adapter = Mock()
    adapter.observe.return_value = observation(more)
    for _ in range(4):
        assert _run_iteration(adapter, agent, 1500) == 1
    assert _run_iteration(adapter, agent, 1500) == 0
    # A genuinely new frame re-arms the answer; the game is not stuck on it.
    adapter.observe.return_value = observation(frame(message="Another message --More--"))
    assert _run_iteration(adapter, agent, 1500) == 1
    assert agent.progress._answered_prompt_resends == 0


# ---------------------------------------------------------------------------
# Issue #2806: production hunger -> bounded inventory probe -> reviewed eat


def listing_frame(lines):
    """A tty inventory-menu frame: no map, no status block, no player glyph."""
    return "\n".join(lines + [""] * 6)


EAT_LISTING = listing_frame([
    "a - a food ration",
    "b - a scroll labeled ZELGO MER",
])

CORPSE_LISTING = listing_frame([
    "a - a newt corpse",
    "b - a scroll labeled ZELGO MER",
])

EAT_PROMPT = frame(message="What do you want to eat? [ab or ?*]", condition="")
EAT_PROMPT_NO_A = frame(message="What do you want to eat? [b or ?*]", condition="")


def test_hungry_probes_inventory_then_eats_only_the_probed_safe_item():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert agent.last_progress_decision.intent == "open_inventory"
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert agent.last_progress_decision.intent == "close_inventory"
    # The probed letter is spent only back on a complete gameplay frame.
    assert act(agent, frame(condition="Hungry", turn=13)) == ["e"]
    assert agent.last_progress_decision.intent == "eat_start"
    assert act(agent, EAT_PROMPT) == ["a"]
    assert agent.last_progress_decision.intent == "eat_select"
    # The meal is an occupation: rest while Hungry persists, never step/bump.
    for turn in range(14, 18):
        assert act(agent, frame(condition="Hungry", turn=turn)) == ["."]
        assert agent.last_progress_decision.intent == "food_recovery"


def test_hungry_with_no_safe_food_falls_closed_into_food_acquisition():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    # Corpses and unproven descriptions are not food candidates.
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    keys = act(agent, frame({"n": "."}, condition="Hungry", turn=13))
    assert agent.last_decision.intent == "seek_food"
    assert agent.last_progress_decision.intent in {
        "food_acquisition", "explore_step", "retreat_step", "rest_turn"}
    # It keeps exploring for food; it never guesses an eat key.
    assert not any(key in {"e", "a", "b"} for key in keys)


def test_hungry_with_empty_inventory_also_falls_closed():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    empty = frame(message="You are empty-handed.", condition="")
    act(agent, empty)
    # Empty listing -> no letter -> no eat command, ever.
    act(agent, frame(condition="Hungry", turn=13))
    assert agent.last_progress_decision.intent != "eat_start"


def test_eat_prompt_that_lost_the_probed_letter_is_cancelled():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry", turn=13)) == ["e"]
    # The bracket no longer offers 'a' (dropped/eaten between frames):
    # abort via Escape, never answer with a different letter.
    assert act(agent, EAT_PROMPT_NO_A) == ["Escape"]
    assert agent.last_progress_decision.intent == "close_inventory"
    after = frame(condition="Hungry", turn=14)
    keys = act(agent, after)
    assert keys != ["a"]


def test_blocking_prompt_still_wins_over_the_hunger_probe():
    agent = brain()
    more = frame(message="A message --More--", condition="Hungry")
    keys = act(agent, more)
    # The pager is answered by the reviewed path; no 'i' is sent at a prompt.
    assert keys == [" "]
    assert agent.last_progress_decision.intent == "advance_message"


def test_wrapped_initial_welcome_pager_is_advanced_in_production_loop():
    agent = brain()
    rows = frame(message="Hello ubuntu, welcome to NetHack!  You are a neutral female gnomish").splitlines()
    rows[1] = "Archeologist.--More--"
    keys = act(agent, "\n".join(rows))
    assert keys == [" "]
    assert agent.last_progress_decision.intent == "advance_message"


def test_food_emergency_also_probes_before_any_eat():
    agent = brain()
    assert act(agent, frame(condition="Weak", hp="4(16)")) == ["i"]
    assert agent.last_progress_decision.intent == "open_inventory"


def test_no_food_probe_is_not_reopened_on_every_frame_without_a_turn_counter():
    # Production NetHack 3.6.7 in this build renders no "T:" status field, so
    # every observed frame has turn=None. The re-probe window must then count
    # acknowledged actions instead of turns, otherwise a probed-listing closes
    # and the menu is re-opened on the next capture (live open/close flicker).
    agent = brain()
    assert act(agent, frame(condition="Hungry", turn=None)) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    for _ in range(4):
        keys = act(agent, frame({"n": "."}, condition="Hungry", turn=None))
        assert keys != ["i"]


def test_no_safe_food_result_keeps_the_full_reprobe_window():
    # The listing's "nothing safe" verdict is the probe result; closing the
    # menu must not shorten the 30-turn window to the generic abandon window.
    agent = brain()
    assert act(agent, frame(condition="Hungry", turn=50)) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry", turn=52)) != ["i"]
    assert agent.progress._inv_block_turns == 30
