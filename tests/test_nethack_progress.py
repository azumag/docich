"""Observed-context and multi-frame production contracts for Issue #490."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from docich.actions import Action
from docich.adapters.base import Observation
from docich.agent.brains import NethackPolicyBrain
from docich.nethack_exploration import (
    DIRECTIONS,
    SEARCH_ATTEMPTS_FIRST_PASS,
    SEARCH_ATTEMPTS_PER_TARGET,
    NethackExplorer,
    visible_safe_step,
)
from docich.nethack_observation import normalize_tty
from docich.nethack_policy import (
    NethackLayeredPolicy,
    PolicyDecision,
    rest_action_for_hold,
    step_out_of_hold,
    turn_ready,
)
from docich.nethack_progress import MAX_ANSWERED_PROMPT_RESENDS, assert_production_safe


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


def brain(state_dir=None):
    g = SimpleNamespace() if state_dir is None else SimpleNamespace(
        state_dir=str(state_dir), repo_root=str(state_dir),
    )
    return NethackPolicyBrain(g, SimpleNamespace(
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


def act_after_noitem_probe(agent, text):
    keys = act(agent, text)
    if keys == ["i"]:
        assert act(agent, CORPSE_LISTING) == ["Escape"]
        return act(agent, text)
    return keys


def test_staircase_down_message_marks_the_current_tile_and_descends():
    # The hero glyph replaces '>' once stepped on, so terrain memory cannot
    # learn a staircase discovered by accident from the map alone. NetHack's
    # floor message is direct visible evidence for the current tile.
    agent = brain()
    keys = act(agent, frame(message="There is a staircase down here."))
    assert keys == [">"]
    assert agent.last_progress_decision.intent == "descend_stairs"


def test_reported_generation_252_diagonal_only_escape():
    # Attachment's public evidence: player (40,14), HP 4/16, adjacent ':' and
    # feline, with '#' only southeast. No production state/credentials needed.
    text = frame({"k": ":", "j": "f", "n": "#"}, hp="4(16)")
    obs = normalize_tty(text)
    assert obs.player == (40, 14)
    assert obs.visible_neighbors() == (" ", ":", " ", " ", " ", " ", "f", "#")
    agent = brain()
    assert act_after_noitem_probe(agent, text) == ["k"]
    assert agent.last_decision.intent == "survival_emergency"
    assert agent.last_progress_decision.intent == "bump_creature"


@pytest.mark.parametrize("key", ["y", "u", "b", "n"])
@pytest.mark.parametrize("glyph", [".", "#", "<", ">"])
def test_each_diagonal_safe_terrain_is_available_to_policy_and_fallback(key, glyph):
    agent = brain()
    assert act(agent, frame({key: glyph})) == [key]
    assert agent.last_progress_decision.intent == "explore_step"
    agent = brain()
    assert act_after_noitem_probe(agent, frame({key: glyph, "k": "d"}, hp="4(16)")) == [key]


@pytest.mark.parametrize("key", [key for _dx, _dy, key in DIRECTIONS])
@pytest.mark.parametrize("glyph", ["d", "f", ":", "&", "'"])
def test_bump_is_last_resort_in_each_direction(key, glyph):
    agent = brain()
    assert act_after_noitem_probe(agent, frame({key: glyph}, hp="4(16)")) == [key]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_cardinal_then_diagonal_escape_precede_bump_even_at_low_hp():
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"k": "d", "h": ".", "n": "#"}, hp="4(16)")) == ["h"]
    assert agent.last_progress_decision.intent == "retreat_step"
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"k": "d", "n": "#"}, hp="4(16)")) == ["n"]


def test_feline_is_not_a_fountain():
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"h": "f"}, hp="4(16)")) == ["h"]
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"h": "{"}, hp="4(16)")) == ["."]


def item_corridor_door_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    # West is a closed door, the hero stands on armor hidden by '@', east is
    # a weapon, and beyond it a visible corridor leads toward fresh coverage.
    # The item-crossing move is legitimate exploration, but the adjacent door
    # is certain progress and must keep its usual priority.
    for x, glyph in ((38, "+"), (39, "@"), (40, ")"), (41, "."), (42, ".")):
        grid[14][x] = glyph
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_item_unblock_step_yields_to_adjacent_door_opening():
    agent = brain()

    assert act(agent, item_corridor_door_frame()) == ["o"]
    assert agent.last_progress_decision.intent == "open_door_start"


def sealed_item_exit_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    # A sealed one-row pocket: wall above/below, hero left of a weapon, and
    # visible corridor beyond the weapon. The blank at x45 is the unmapped
    # frontier. Strict terrain-only reachability cannot cross the weapon, but
    # the reviewed item route can.
    for x in range(34, 46):
        grid[13][x] = "-"
        grid[15][x] = "-"
    grid[14][34] = "|"
    for x in range(35, 39):
        grid[14][x] = "."
    grid[14][39] = "@"
    grid[14][40] = ")"
    for x in range(41, 45):
        grid[14][x] = "."
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_item_exit_to_unexplored_corridor_preempts_hidden_search():
    agent = brain()

    assert act(agent, sealed_item_exit_frame()) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def boulder_item_exit_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    # Same fresh item exit as above, but a pushable boulder is west. The item
    # tile itself was crossed before; what matters for priority is the fresh
    # corridor beyond it, not the item tile's own visit count.
    for x in range(34, 46):
        grid[13][x] = "-"
        grid[15][x] = "-"
    grid[14][34] = "|"
    for x in range(35, 38):
        grid[14][x] = "."
    grid[14][38] = "`"
    grid[14][39] = "@"
    grid[14][40] = ")"
    for x in range(41, 45):
        grid[14][x] = "."
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_boulder_push_does_not_preempt_a_fresh_item_exit():
    agent = brain()
    agent.policy.explorer.memory.level(1).visits[(40, 14)] = 1

    assert act(agent, boulder_item_exit_frame()) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def boulder_item_dead_end_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    for x in range(34, 46):
        grid[13][x] = "-"
        grid[15][x] = "-"
    grid[14][34] = "|"
    for x in range(35, 38):
        grid[14][x] = "."
    grid[14][38] = "`"
    grid[14][39] = "@"
    grid[14][40] = ")"
    for x in range(41, 45):
        grid[14][x] = "."
    grid[14][45] = "|"
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def blank_rock_item_dead_end_frame(player_x: int) -> str:
    grid = [list(" " * 80) for _ in range(18)]
    # Corridor rock outside the visible floor is blank, so the corridor end
    # still touches blank cells even after it has been fully visited. That
    # structural blankness alone must not keep the item route "fresh" forever.
    grid[14][38] = "`"
    grid[14][40] = ")"
    for x in range(41, 45):
        grid[14][x] = "."
    grid[14][player_x] = "@"
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def blank_rock_item_deep_floor_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][38] = "`"
    grid[14][40] = ")"
    for x in range(41, 48):
        grid[14][x] = "."
    # The corridor mouth at x44 still touches blank rock north/south, so it
    # remains a frontier even after being visited. The visible room floor at
    # x45-47 is enclosed and therefore not itself frontier-shaped.
    for x in range(45, 48):
        grid[13][x] = "-"
        grid[15][x] = "-"
    grid[14][48] = "|"
    grid[14][39] = "@"
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_boulder_push_does_not_preempt_unvisited_floor_beyond_a_visited_item_corridor():
    agent = brain()
    memory = agent.policy.explorer.memory.level(1)
    # The item and the visible corridor were crossed, but x45 is visible room
    # floor that has never been entered. The visited corridor end can still be
    # selected as the frontier destination, so destination visits alone are
    # insufficient evidence that the item route is exhausted.
    for x in range(40, 45):
        memory.visits[(x, 14)] = 1

    assert act(agent, blank_rock_item_deep_floor_frame()) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def diagonal_only_item_floor_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][38] = "`"
    grid[14][39] = "@"
    grid[14][40] = ")"
    grid[14][41] = "."
    grid[13][42] = "."
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_boulder_push_applies_when_item_floor_is_only_diagonally_reachable():
    agent = brain()
    memory = agent.policy.explorer.memory.level(1)
    memory.visits[(40, 14)] = 1
    memory.visits[(41, 14)] = 1

    # The unvisited tile at (42,13) is only diagonal from the visited corridor.
    # Cardinal-first exploration cannot actually choose it while the cardinal
    # corridor route exists, so it must not suppress the boulder push.
    assert act(agent, diagonal_only_item_floor_frame()) == ["h"]
    assert agent.last_progress_decision.intent == "push_boulder"


def pet_blocked_item_floor_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][38] = "`"
    grid[14][39] = "@"
    grid[14][40] = ")"
    grid[14][41] = "d"
    grid[14][42] = "."
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_boulder_push_yields_when_pet_blocked_item_route_reaches_unvisited_floor():
    agent = brain()
    agent.policy.explorer.memory.level(1).visits[(40, 14)] = 1

    assert act(agent, pet_blocked_item_floor_frame()) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def converging_item_routes_frame() -> str:
    grid = [list(" " * 80) for _ in range(18)]
    grid[14][39] = "`"
    grid[14][40] = "@"
    grid[14][41] = ")"
    grid[13][40] = ")"
    # East branch: longer, but contains visited frontier-shaped corridor.
    grid[14][42] = "."
    grid[13][42] = "."
    grid[12][42] = "."
    # North branch: shorter route to the same unvisited converging floor.
    grid[12][40] = "."
    grid[12][41] = "."
    # Enclose the north branch and convergence enough that the east branch is
    # the frontier-preferred exploration choice.
    grid[11][40] = "-"
    grid[11][41] = "-"
    grid[12][39] = "|"
    grid[13][41] = "-"
    return "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:12 ",
    ])


def test_boulder_push_yields_when_converging_item_route_reaches_unvisited_floor():
    agent = brain()
    memory = agent.policy.explorer.memory.level(1)
    for pos in (
        (41, 14), (40, 13),
        (42, 14), (42, 13), (42, 12), (40, 12),
    ):
        memory.visits[pos] = 1

    assert act(agent, converging_item_routes_frame()) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def test_boulder_push_resumes_after_a_blank_rock_item_dead_end_is_explored():
    agent = brain()

    assert act(agent, blank_rock_item_dead_end_frame(39)) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"
    for player_x in (40, 41, 42, 43, 44):
        act(agent, blank_rock_item_dead_end_frame(player_x))

    assert act(agent, blank_rock_item_dead_end_frame(39)) == ["h"]
    assert agent.last_progress_decision.intent == "push_boulder"


def test_boulder_push_still_applies_when_the_item_dead_end_is_explored():
    agent = brain()
    memory = agent.policy.explorer.memory.level(1)
    for x in range(40, 45):
        memory.visits[(x, 14)] = 1

    assert act(agent, boulder_item_dead_end_frame()) == ["h"]
    assert agent.last_progress_decision.intent == "push_boulder"


def test_a_floor_item_blocking_the_only_route_is_a_bounded_unblock_step():
    # Live 2026-12-02: the hero was boxed in by a boulder (west) and a potion
    # (east) with the corridor beyond the potion. No passable neighbor existed,
    # so the old fallback rested at full HP for the rest of the session.
    agent = brain()
    assert act(agent, frame({"h": "`", "l": "!"})) == ["l"]
    assert agent.last_progress_decision.intent == "unblock_step"


def test_boulder_push_waits_until_visible_routes_are_explored():
    agent = brain()
    text = frame({"h": "#", "l": "`"})
    # West is still unvisited: ordinary coverage wins over pushing.
    assert act(agent, text) == ["h"]
    assert agent.last_progress_decision.intent in {"explore_step", "retreat_step"}

    agent = brain()
    agent.policy.explorer.memory.level(1).visits[(39, 14)] = 2
    assert act(agent, text) == ["l"]
    assert agent.last_progress_decision.intent == "push_boulder"


def test_failed_boulder_push_is_bounded_even_when_the_squeeze_advances_time():
    from docich.nethack_progress import NethackProgressResolver

    explorer = NethackExplorer()
    resolver = NethackProgressResolver()
    before = normalize_tty(frame({"h": "`"}, turn=100))
    decision = PolicyDecision(
        "tactical", "push_boulder", "test", (Action(type="text", text="h"),)
    )
    resolver.observe(before, explorer)
    resolver.sent(decision, before)
    failure = normalize_tty(
        frame({"h": "`"}, message="You try to move the boulder, but in vain.", turn=101)
    )
    resolver.observe(failure, explorer)
    assert ((40, 14), "h") not in explorer.blocked_steps

    resolver.observe(before, explorer)
    resolver.sent(decision, before)
    resolver.observe(failure, explorer)
    assert ((40, 14), "h") in explorer.blocked_steps


def test_failed_push_behind_a_pager_blocks_the_pre_push_position():
    # Validation val7-c: the failure text only ever appears inside the pager
    # ("in vain.--More--"), the hero then squeezes into the boulder's own
    # square, and the loop stepped back east to push west again 300 times.
    # Evidence must survive the pager and the block must key the tile the
    # push was made from, not the post-squeeze one.
    from docich.nethack_progress import NethackProgressResolver

    explorer = NethackExplorer()
    resolver = NethackProgressResolver()
    before = normalize_tty(frame({"h": "`"}, turn=100))
    decision = PolicyDecision(
        "tactical", "push_boulder", "test", (Action(type="text", text="h"),)
    )

    def cycle(turn):
        resolver.observe(before, explorer)
        resolver.sent(decision, before)
        # The failure text exists only inside the --More-- page.
        pager = normalize_tty(frame(
            {"h": "`"}, message="You try to move the boulder, but in vain.--More--", turn=turn,
        ))
        assert pager.prompt == "more"
        resolver.observe(pager, explorer)
        # After the page, the squeeze has moved the hero into the boulder's
        # square (one tile west) and the failure text is gone.
        squeezed_grid = frame({"l": "`"}, turn=turn)
        squeezed = normalize_tty(squeezed_grid)
        # emulate the squeeze by shifting the hero west: craft from the same
        # layout with @ moved by rewriting the frame text
        rows = squeezed_grid.splitlines()
        rows[15] = rows[15].replace("@", " ", 1)
        rows[15] = rows[15][:39] + "@" + rows[15][40:]
        squeezed = normalize_tty("\n".join(rows))
        assert squeezed.player == (39, 14)
        resolver.observe(squeezed, explorer)

    cycle(101)
    assert explorer.failed_pushes.get((1, 40, 14, "h"), 0) == 1
    cycle(103)
    assert explorer.failed_pushes.get((1, 40, 14, "h"), 0) == 2


def test_push_boulder_assertion_requires_a_visible_cardinal_boulder():
    observation = normalize_tty(frame({"l": "`"}))
    assert_production_safe(
        PolicyDecision("tactical", "push_boulder", "x", (Action(type="text", text="l"),)),
        observation,
    )
    with pytest.raises(RuntimeError):
        assert_production_safe(
            PolicyDecision("tactical", "push_boulder", "x", (Action(type="text", text="h"),)),
            observation,
        )


def test_unblock_step_is_not_used_beside_a_visible_creature():
    agent = brain()
    assert act(agent, frame({"h": "`", "l": "!", "k": "d"})) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_item_route_beside_a_hostile_never_reaches_the_item_tile():
    # Validation harness 2026-12-24 (val2-c): a bat pressed from the east while
    # the only step-out route was an armor item west. The old fallback emitted
    # unblock_step/retreat_step onto the item despite the contact and the
    # production boundary raised "production action violates its observed
    # context", killing the run. The reviewed answer beside a hostile is the
    # ordinary contact path, never the item tile.
    agent = brain()
    keys = act(agent, frame({"l": "e", "h": "["}, hp="19(23)", depth=2, turn=691))
    assert keys == ["l"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_a_bat_in_contact_is_engaged_not_endlessly_retreated_from():
    # Bats are speed 20 and cannot be outrun; validation val2-c lost HP over
    # 8+ turns of retreat oscillation beside one. B joined the melee engage
    # list, so contact means one ordinary bump even with open floor behind.
    agent = brain()
    keys = act(agent, frame({"l": "B", "h": ".", "k": ".", "j": "."}, depth=2))
    assert keys == ["l"]
    assert agent.last_progress_decision.intent == "bump_creature"


def _stagnant_walled_agent(turn=200):
    """A brain whose hero sat in a tiny wall/blank pocket without any terrain
    change for long enough that only a hidden passage explains the deadlock."""
    agent = brain()
    act(agent, frame({"k": "-", "h": "-"}, turn=turn - 100))
    act(agent, frame({"k": "-", "h": "-"}, turn=turn - 50))
    return agent, frame({"k": "-", "h": "-"}, turn=turn)


def test_stagnant_pocket_triggers_manual_wall_search():
    # Validation val2-b: the hero oscillated 567+567 retreat/explore steps in
    # one small room for an entire run. NetHack levels are always connected,
    # so a covered pocket means a secret door/corridor -- the reviewed answer
    # is the ordinary one-turn search command, never endless oscillation.
    agent, text = _stagnant_walled_agent()
    keys = act(agent, text)
    assert keys == ["s"]
    assert agent.last_progress_decision.intent == "search_hidden"


def test_search_mode_waits_for_real_stagnation():
    # The same pocket freshly entered is not a secret-door case: 30 unchanged
    # turns are below the reviewed 80-turn stagnation window.
    agent = brain()
    act(agent, frame({"k": "-", "h": "-"}, turn=100))
    keys = act(agent, frame({"k": "-", "h": "-"}, turn=130))
    assert keys != ["s"]
    assert agent.last_progress_decision.intent != "search_hidden"


def test_wall_search_is_bounded_per_covered_target_cell():
    explorer = NethackExplorer()
    obs = normalize_tty(frame({"k": "-", "h": "-"}, turn=200))
    explorer.memory.update(obs)
    memory = explorer.memory.level(1)
    memory.visits[(40, 14)] = 5
    explorer.memory.last_change[1] = (memory.map_version, 100)
    step = explorer.plan_search_step(obs)
    assert step is not None and step.key == "s"
    # The search budget belongs to the covered wall cells, not the hero tile.
    # Otherwise stepping one tile sideways multiplies the same stochastic
    # search by overlapping positions (validation r1: 26 positions x 12 searches
    # on Dlvl1 ended in starvation). After the twelve-scan first pass a sealed
    # pocket with no fresher candidate may use the bounded second pass; after
    # the final per-target budget the planner stops instead of burning the
    # whole nutrition budget on one wall.
    assert explorer._search_coverage_targets(obs, (40, 14), memory) == frozenset({(40, 13), (39, 14)})
    for target in ((40, 13), (39, 14)):
        memory.search_coverage[target] = SEARCH_ATTEMPTS_FIRST_PASS
    step = explorer.plan_search_step(obs)
    assert step is not None and step.key == "s"
    for target in ((40, 13), (39, 14)):
        memory.search_coverage[target] = SEARCH_ATTEMPTS_PER_TARGET
    assert memory.searches.get((40, 14), 0) == 0
    assert explorer.plan_search_step(obs) is None


def test_first_pass_searches_fresh_segments_before_second_pass_repeats():
    grid = [list(" " * 80) for _ in range(18)]
    grid[13][38:43] = list("-----")
    grid[14][38:43] = list("##@##")
    text = "\n".join([
        "", *("".join(row) for row in grid),
        "Dlvl:1 HP:16(16) Pw:2(2) AC:6 Xp:1",
        "T:200",
    ])
    explorer = NethackExplorer()
    obs = normalize_tty(text)
    explorer.memory.update(obs)
    memory = explorer.memory.level(1)
    memory.visits[(40, 14)] = 5
    explorer.memory.last_change[1] = (memory.map_version, 100)
    # The three wall cells covered from the current tile finished their first
    # pass. The same cells overlap the neighbouring positions, but each side
    # still has one fresh wall cell at x=38/x=42. Spending the second-pass
    # budget here before scanning those fresh cells would invert the nutrition
    # order: prove the rest of the frontier first, then repeat if it all failed.
    for target in ((39, 13), (40, 13), (41, 13)):
        memory.search_coverage[target] = SEARCH_ATTEMPTS_FIRST_PASS
    step = explorer.plan_search_step(obs)
    assert step is not None
    assert step.key in {"h", "l"}
    assert step.target != (40, 14)


def test_note_search_counts_every_covered_target_cell():
    explorer = NethackExplorer()
    obs = normalize_tty(frame({"k": "-", "h": "-"}, turn=200))
    explorer.memory.update(obs)
    memory = explorer.memory.level(1)
    explorer.note_search(obs)
    assert memory.searches[(40, 14)] == 1
    assert memory.search_coverage[(40, 13)] == 1
    assert memory.search_coverage[(39, 14)] == 1


def test_blank_dead_end_is_a_search_target_even_on_shallow_levels():
    # Production runs NetHack 3.6.7. The 3.7 generator removed secret doors
    # and corridors from the first two levels, but that invariant must not be
    # back-ported here: a shallow 3.6 corridor endpoint can hide a passage.
    for depth in (1, 2):
        explorer = NethackExplorer()
        obs = normalize_tty(frame({"h": "#"}, turn=200, depth=depth))
        explorer.memory.update(obs)
        memory = explorer.memory.level(depth)
        memory.seen[(40, 14)] = "#"
        memory.visits[(40, 14)] = 5
        explorer.memory.last_change[depth] = (memory.map_version, 100)
        step = explorer.plan_search_step(obs)
        assert step is not None and step.key == "s"


def test_known_open_doorway_is_not_searched_as_wall_but_can_hide_a_passage():
    explorer = NethackExplorer()
    obs = normalize_tty(frame({}, turn=200, depth=3))
    explorer.memory.update(obs)
    memory = explorer.memory.level(3)
    # The hero is standing in a doorway whose open-door glyph is remembered.
    # '-' is also a wall glyph, so without door memory the planner would burn
    # its search budget re-scanning a door that is already known open.
    memory.doors.add((40, 14))
    memory.seen[(40, 14)] = "-"
    targets = explorer._search_coverage_targets(obs, (40, 14), memory)
    assert (40, 14) not in targets
    assert (40, 13) in targets  # blank rock beyond the doorway endpoint
    memory.visits[(40, 14)] = 5
    explorer.memory.last_change[3] = (memory.map_version, 100)
    step = explorer.plan_search_step(obs)
    assert step is not None and step.key == "s"


def test_open_door_glyph_without_door_memory_is_not_blank_corridor_evidence():
    explorer = NethackExplorer()
    obs = normalize_tty(frame({}, turn=200, depth=3))
    explorer.memory.update(obs)
    memory = explorer.memory.level(3)
    memory.seen[(40, 14)] = "-"
    assert explorer._search_coverage_targets(obs, (40, 14), memory) == frozenset()


def test_blank_dead_end_requires_corridor_context():
    def prepared(depth, neighbors):
        explorer = NethackExplorer()
        obs = normalize_tty(frame(neighbors, turn=200, depth=depth))
        explorer.memory.update(obs)
        memory = explorer.memory.level(depth)
        memory.seen[(40, 14)] = "#" if neighbors.get("h") == "#" else "."
        memory.visits[(40, 14)] = 5
        explorer.memory.last_change[depth] = (memory.map_version, 100)
        return explorer, obs

    # In corridor context a blank beyond the endpoint may be a secret passage.
    explorer, obs = prepared(3, {"h": "#"})
    step = explorer.plan_search_step(obs)
    assert step is not None and step.key == "s"

    # The same blank around room floor is only rock; hidden room exits are
    # secret doors in wall glyphs, not arbitrary blank target cells.
    explorer, obs = prepared(3, {"h": "."})
    assert explorer.plan_search_step(obs) is None


def test_new_terrain_discovery_cancels_search_mode():
    # A wall turning into a door (or any newly revealed terrain) is exactly
    # the progress the search is for; ordinary exploration resumes at once.
    explorer = NethackExplorer()
    obs = normalize_tty(frame({"k": "-", "h": "-"}, turn=200))
    explorer.memory.update(obs)
    memory = explorer.memory.level(1)
    memory.visits[(40, 14)] = 5
    explorer.memory.last_change[1] = (memory.map_version, 100)
    assert explorer.plan_search_step(obs) is not None
    opened = normalize_tty(frame({"k": "-", "h": "+"}, turn=201))
    assert explorer.plan_search_step(opened) is None


def test_search_hidden_assertion_requires_calm_contact_free_frame():
    observation = normalize_tty(frame({"k": "-"}, turn=200))
    assert_production_safe(
        PolicyDecision("tactical", "search_hidden", "x", (Action(type="text", text="s"),)),
        observation,
    )
    with pytest.raises(RuntimeError):
        assert_production_safe(
            PolicyDecision("tactical", "search_hidden", "x", (Action(type="text", text="h"),)),
            observation,
        )
    contact = normalize_tty(frame({"k": "-", "l": "B"}, turn=200))
    with pytest.raises(RuntimeError):
        assert_production_safe(
            PolicyDecision("tactical", "search_hidden", "x", (Action(type="text", text="s"),)),
            contact,
        )


def _kick_scenario():
    """Resolver+policy pair with a verified locked door north of the hero."""
    from docich.nethack_progress import NethackProgressResolver

    policy = NethackLayeredPolicy()
    resolver = NethackProgressResolver()
    resolver._attempted_doors.add((1, 40, 13))
    policy.explorer.failed_doors.add((1, 40, 13))
    return policy, resolver


def _kick_step(policy, resolver, text):
    obs = normalize_tty(text)
    policy.explorer.memory.update(obs)
    resolver.observe(obs, policy.explorer)
    decision = policy.decide(obs)
    out = resolver.resolve(decision, obs, policy.explorer)
    keys = [action.text for action in out.actions]
    if out.actions:
        resolver.sent(out, obs)
    return out.intent, keys


def test_locked_door_kick_sequence_one_key_per_frame():
    # Validation val2-b: "This door is locked." then 1023 turns of oscillation
    # -- the whole level sat behind one locked door. The reviewed recovery is
    # the #kick extended command, typed one verified key per frame exactly
    # like #pray, then the direction of the same locked door.
    policy, resolver = _kick_scenario()
    nb = {"k": "+"}
    assert _kick_step(policy, resolver, frame(nb, turn=100))[0] != "kick_door"
    _kick_step(policy, resolver, frame(nb, turn=150))
    intent, keys = _kick_step(policy, resolver, frame(nb, turn=200))
    assert (intent, keys) == ("kick_door", ["#"])
    for echo, expect in (("#", "k"), ("#k", "i"), ("#ki", "c"), ("#kic", "k"), ("#kick", "\n")):
        intent, keys = _kick_step(policy, resolver, frame(nb, message=echo, turn=200))
        assert (intent, keys) == ("kick_door", [expect])
    intent, keys = _kick_step(policy, resolver, frame(nb, message="In what direction?", turn=200))
    assert (intent, keys) == ("kick_door", ["k"])


def test_failed_kick_is_counted_and_bounded_per_door():
    policy, resolver = _kick_scenario()
    nb = {"k": "+"}
    _kick_step(policy, resolver, frame(nb, turn=100))
    _kick_step(policy, resolver, frame(nb, turn=150))
    # Complete one sequence, then reconcile the WHAMMM failure frame.
    _kick_step(policy, resolver, frame(nb, turn=200))
    for echo in ("#", "#k", "#ki", "#kic", "#kick"):
        _kick_step(policy, resolver, frame(nb, message=echo, turn=200))
    _kick_step(policy, resolver, frame(nb, message="In what direction?", turn=200))
    _kick_step(policy, resolver, frame(nb, message="WHAMMM!!!", turn=201))
    assert policy.explorer.door_kicks[(1, 40, 13)] == 1
    # The sequence re-arms for another bounded attempt while the pocket stays
    # stagnant, but never past the reviewed per-door budget.
    intent, keys = _kick_step(policy, resolver, frame(nb, turn=202))
    assert (intent, keys) == ("kick_door", ["#"])
    policy.explorer.door_kicks[(1, 40, 13)] = 10
    policy2, resolver2 = _kick_scenario()
    policy2.explorer.door_kicks[(1, 40, 13)] = 10
    _kick_step(policy2, resolver2, frame(nb, turn=100))
    _kick_step(policy2, resolver2, frame(nb, turn=150))
    intent, keys = _kick_step(policy2, resolver2, frame(nb, turn=200))
    assert intent != "kick_door"


def test_kick_waits_for_real_stagnation():
    policy, resolver = _kick_scenario()
    nb = {"k": "+"}
    _kick_step(policy, resolver, frame(nb, turn=100))
    intent, keys = _kick_step(policy, resolver, frame(nb, turn=130))
    assert intent != "kick_door"


def test_successful_kick_clears_the_failed_door():
    policy, resolver = _kick_scenario()
    nb = {"k": "+"}
    _kick_step(policy, resolver, frame(nb, turn=100))
    _kick_step(policy, resolver, frame(nb, turn=150))
    _kick_step(policy, resolver, frame(nb, turn=200))
    for echo in ("#", "#k", "#ki", "#kic", "#kick"):
        _kick_step(policy, resolver, frame(nb, message=echo, turn=200))
    _kick_step(policy, resolver, frame(nb, message="In what direction?", turn=200))
    # The door crashes open: the tile is no longer '+', so the failed mark
    # must clear and the tile becomes remembered as opened.
    opened = {"k": "-"}
    _kick_step(policy, resolver, frame(opened, message="As you kick the door, it crashes open!", turn=201))
    assert (1, 40, 13) not in policy.explorer.failed_doors
    assert (1, 40, 13) in policy.explorer.opened_doors
    assert policy.explorer.door_kicks.get((1, 40, 13), 0) == 0


def test_kick_approach_does_not_step_when_already_door_adjacent():
    # Validation val6-a: the approach planner ping-ponged the hero between
    # two door-adjacent tiles for hundreds of turns. Standing on a kick
    # position must produce no approach step at all -- either the direct kick
    # fires, or the door is deliberately left alone.
    from docich.nethack_exploration import NethackExplorer

    explorer = NethackExplorer()
    obs = normalize_tty(frame({"k": "+"}, turn=100))
    memory = explorer.memory.update(obs)
    explorer.failed_doors.add((1, 40, 13))
    explorer._stagnant_latch[1] = memory.map_version
    assert explorer.plan_kick_approach(obs) is None


def test_visibly_open_door_is_forgotten_from_failed_doors():
    # Validation val6-a: a door the hero's own kick destroyed stayed in
    # failed_doors when the result frame was lost to a pager, and the phantom
    # kept drawing kick approaches forever. Once the tile is visible and no
    # longer '+', the failed memory is wrong and must be pruned.
    from docich.nethack_exploration import NethackExplorer

    explorer = NethackExplorer()
    obs = normalize_tty(frame({"k": "."}, turn=100))
    memory = explorer.memory.update(obs)
    explorer.failed_doors.add((1, 40, 13))
    explorer._stagnant_latch[1] = memory.map_version
    explorer.plan_kick_approach(obs)
    assert (1, 40, 13) not in explorer.failed_doors
    # A still-closed visible door is kept, and an unseen tile is never pruned.
    explorer2 = NethackExplorer()
    obs2 = normalize_tty(frame({"k": "+"}, turn=100))
    memory2 = explorer2.memory.update(obs2)
    explorer2.failed_doors.add((1, 40, 13))
    explorer2._stagnant_latch[1] = memory2.map_version
    explorer2.plan_kick_approach(obs2)
    assert (1, 40, 13) in explorer2.failed_doors


def test_a_zombie_in_contact_is_engaged_not_prayed_past():
    # Validation val4-b 2026-12-25: a kobold zombie (uppercase Z, not the
    # lowercase zruty) beat the hero to death during a prayer freeze while
    # the policy never once fought it. Zombies are slow melee-only creatures;
    # contact means one ordinary bump even with open floor behind.
    agent = brain()
    keys = act(agent, frame({"l": "Z", "h": ".", "k": ".", "j": "."}, depth=2))
    assert keys == ["l"]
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
def test_starvation_moves_toward_food_unless_fainted(condition, hp):
    # Waiting does not reduce hunger: nutrition is spent per turn either way.
    # Once the inventory probe finds nothing safe, conscious starvation tiers
    # use visible terrain to search for food; only the unconscious Fainted
    # state remains input-gated.
    text = frame({"k": "d", "n": "#"}, hp=hp, condition=condition)
    agent = brain()
    if act(agent, text) == ["i"]:
        assert act(agent, CORPSE_LISTING) == ["Escape"]
    expected = "." if condition == "Fainted" else "n"
    assert act(agent, text) == [expected]
    assert agent.last_decision.intent == "food_emergency"
    expected_intent = "rest_turn" if condition == "Fainted" else "explore_step"
    assert agent.last_progress_decision.intent == expected_intent
    obs = normalize_tty(text)
    fake = PolicyDecision("strategic", "survival_emergency", "test", requires_llm=True)
    step = step_out_of_hold(fake, obs, NethackExplorer())
    if condition == "Fainted":
        assert step is None
    else:
        assert step is not None and step.text == "n"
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


def test_weak_beside_a_weak_hostile_engages_instead_of_starving_in_place():
    # Waiting cannot improve hunger; when no food is visible or carried, a
    # weak hero may still remove a weak attacker blocking the only space.
    text = frame({"k": ":"}, hp="16(16)", condition="Weak")
    agent = brain()
    assert act(agent, text) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, text) == ["k"]
    assert agent.last_decision.intent == "food_emergency"
    assert agent.last_progress_decision.intent == "bump_creature"
    obs = normalize_tty(text)
    decision = PolicyDecision("strategic", "food_emergency", "test", requires_llm=True)
    assert rest_action_for_hold(decision, obs).text == "."


@pytest.mark.parametrize("condition", ["Blind", "Conf", "Stun", "Hallu"])
@pytest.mark.parametrize("hp", ["16(16)", "4(16)"])
def test_impairment_never_moves_or_bumps_but_may_wait(condition, hp):
    # movement_ready stays false (no move, no bump even beside a creature) ...
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"k": "d", "n": "#"}, hp=hp, condition=condition)) == ["."]
    # ... and the wait turn is always available on a complete frame
    agent = brain()
    assert act_after_noitem_probe(agent, frame({"n": "#"}, hp=hp, condition=condition)) == ["."]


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
    "What do you want to call this kitten?",
    "What do you want to name an object?",
    "Call a potion:",
])
def test_optional_naming_prompt_is_cancelled_without_llm(message, tmp_path):
    text = frame(message=message)
    assert normalize_tty(text).prompt == "text"
    agent = brain(tmp_path)
    assert act(agent, text, canonical=READY) == ["Escape"]
    assert agent.last_progress_decision.intent == "cancel_text_prompt"


def test_cancel_text_prompt_escape_is_rejected_outside_a_text_prompt():
    decision = PolicyDecision(
        "tactical", "cancel_text_prompt", "test",
        (Action(type="special", key="Escape"),),
    )
    assert_production_safe(decision, normalize_tty(frame(message="Call a potion:")))
    for message in ("", "Really quit? [yn]"):
        with pytest.raises(RuntimeError):
            assert_production_safe(decision, normalize_tty(frame(message=message)))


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
    agent = brain()
    assert act_after_noitem_probe(agent, text) == ["n"]


@pytest.mark.parametrize("length", [60, 73, 78])
@pytest.mark.parametrize("map_row", ["-" * 80, "#" * 80, "dfyn" * 20, "[yn" * 26])
def test_long_normal_message_and_next_map_row_keep_progress(length, map_row):
    message = "You see " + "x" * (length - len("You see .")) + "."
    lines = frame({"n": "#", "k": "d"}, message=message, hp="4(16)").splitlines()
    lines[1] = map_row
    text = "\n".join(lines)
    assert normalize_tty(text).prompt == "none"
    agent = brain()
    assert act_after_noitem_probe(agent, text) == ["n"]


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
    ("You have a little trouble lifting a dwarf corpse.  Continue? [ynq] (n)", "decline_burden"),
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
    assert act_after_noitem_probe(agent, text) == ["b"]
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
        combat_frame = frame({"h": ":"}, turn=turn, message="You miss the newt.")
        assert act_after_noitem_probe(agent, combat_frame) == ["h"]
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
    assert act_after_noitem_probe(agent, text) == ["n"]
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
        frame({"k": "d", "n": "#"}),
        frame({"k": "d", "n": "#"}, message="Really attack the dog? [yn] (n)"),
        frame({"k": "d", "n": "#"}, message="Really attack the dog? [yn] (n)"),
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
    assert act(agent, frame({"k": "d", "n": "#"})) == ["n"]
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


@pytest.mark.parametrize("message", [
    "Call a ruby potion:",
    "What do you want to name this long sword?",
])
def test_blocking_text_prompt_gets_bounded_safe_escape_when_canonical_ready(message, tmp_path):
    agent = brain(tmp_path)
    text = frame(message=message)
    assert normalize_tty(text).prompt == "text"

    assert act(agent, text, canonical=READY) == ["Escape"]
    assert agent.last_decision.intent == "prompt_decision"
    # Like a dropped --More-- acknowledgement, an unchanged prompt may receive
    # a bounded re-send; it must never become an unlimited Escape loop.
    for _ in range(MAX_ANSWERED_PROMPT_RESENDS):
        assert act(agent, text, canonical=READY) == ["Escape"]
    assert act(agent, text, canonical=READY) == []
    assert agent.last_progress_decision.intent == "progress_blocked"


@pytest.mark.parametrize("message", [
    "Call a ruby potion:",
    "What do you want to name this long sword?",
])
def test_blocking_text_prompt_answer_requires_ready_canonical(message, tmp_path):
    agent = brain(tmp_path)
    text = frame(message=message)

    assert act(agent, text) == []
    busy = {**READY, "request_id": "boundary-in-progress"}
    assert act(agent, text, canonical=busy) == []


def test_rejected_deterministic_text_cancel_retries_when_canonical_becomes_ready(tmp_path):
    agent = brain(tmp_path)
    text = frame(message="Call a ruby potion:")
    busy = {**READY, "request_id": "boundary-in-progress"}
    assert act(agent, text, canonical=busy) == []
    assert act(agent, text, canonical=READY) == ["Escape"]
    assert agent.last_progress_decision.intent == "cancel_text_prompt"


def test_rejected_advisory_prompt_answer_is_not_suppressed_forever(tmp_path):
    # Production 2026-12-26/27: the strategist sidecar was disabled, so the
    # deterministic default Escape was the only answer to a blocking prompt.
    # The advisory controller marked that frame answered when it *proposed*
    # the key, before the canonical/fresh-frame send gate accepted it; one
    # rejection therefore suppressed every retry for the rest of the session.
    agent = brain(tmp_path)
    # Force the legacy advisory path even where the newer deterministic
    # resolver would otherwise own this particular optional naming prompt.
    agent.progress.resolve = lambda decision, obs, explorer: decision
    text = frame(message="Call a ruby potion:")
    assert normalize_tty(text).prompt == "text"
    busy = {**READY, "request_id": "boundary-in-progress"}
    assert act(agent, text, canonical=busy) == []
    assert act(agent, text, canonical=READY) == ["Escape"]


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
    # End-to-end: boxed-in hero behind a full-width banner does not hold
    # input-free (0 actions deadlock). `#` is a passable corridor glyph, so
    # walls here are `-`/`|` only. The pocket is sealed with zero exploration
    # frontier, so the reviewed answer is the bounded wall search rather than
    # a bare wait: a secret door is the only way out of a fully sealed box,
    # and resting forever is starvation. Once the position cap is spent the
    # planner falls back to the explicit wait as before.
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
    assert act(agent, text) == ["s"]
    assert agent.last_progress_decision.intent == "search_hidden"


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

SIDE_BY_SIDE_EAT_LISTING = (
    "                               Coins\n"
    "                               $ - 2 gold pieces\n"
    "              -------          Weapons\n"
    "              |.....|          a - a +1 long sword (weapon in hand)\n"
    "              |.....-    ..... b - a +0 dagger (alternate weapon; not wielded)\n"
    "              |.....|          Armor\n"
    "              |.....|          c - an uncursed +3 small shield (being worn)\n"
    "              |....$|          Comestibles\n"
    " -------     #...@d.|          d - an uncursed food ration\n"
    " |.....$######-----.-          (end)\n"
    " |$x..<|           #######\n"
    " |$....|                 #\n"
    " |.....|                 #\n"
    " |.....|                 |\n"
    " -------                 .\n"
    "                        ...\n"
    "                        ...\n"
    "                       .....\n"
    "                      -------\n"
    "\n"
    "\n"
    "\n"
    "Bot1 the Stripling             St:18 Dx:14 Co:18 In:7 Wi:10 Ch:8 Lawful\n"
    "Dlvl:1 $:2 HP:16(16) Pw:2(2) AC:6 Xp:1 T:808 Hungry"
)

CORPSE_LISTING = listing_frame([
    "a - a newt corpse",
    "b - a scroll labeled ZELGO MER",
])

EAT_PROMPT = frame(message="What do you want to eat? [ab or ?*]", condition="")
EAT_PROMPT_NO_A = frame(message="What do you want to eat? [b or ?*]", condition="")
HEALING_LISTING = listing_frame([
    "a - an uncursed potion of healing",
    "b - a scroll labeled ZELGO MER",
])
DRINK_PROMPT = frame(message="What do you want to drink? [ab or ?*]", condition="")
DART_LISTING = listing_frame([
    "a - a scroll labeled ZELGO MER",
    "b - 30 +2 darts (at the ready)",
])
DART_AND_HEALING_LISTING = listing_frame([
    "a - a scroll labeled ZELGO MER",
    "b - 30 +2 darts (at the ready)",
    "c - an uncursed potion of extra healing",
])
THROW_PROMPT = frame({"k": "o"}, message="What do you want to throw? [ab or ?*]", condition="")
THROW_DIRECTION_PROMPT = frame({"k": "o"}, message="In what direction?", condition="")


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


def test_hungry_side_by_side_inventory_overlay_reaches_the_food_ration():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, SIDE_BY_SIDE_EAT_LISTING) == ["Escape"]
    assert agent.last_progress_decision.intent == "close_inventory"
    assert act(agent, frame(condition="Hungry", turn=809)) == ["e"]
    assert agent.last_progress_decision.intent == "eat_start"
    prompt = frame(message="What do you want to eat? [de or ?*]", condition="")
    assert act(agent, prompt) == ["d"]
    assert agent.last_progress_decision.intent == "eat_select"


def test_inventory_overlay_is_not_terrain_even_for_a_direct_memory_update():
    explorer = NethackExplorer()
    overlay = normalize_tty(SIDE_BY_SIDE_EAT_LISTING, cols=80, rows=24)

    explorer.memory.update(overlay)

    assert explorer.memory.level(1).doors == set()


def test_side_by_side_inventory_plus_values_are_not_recorded_as_doors():
    # The tty overlay keeps the dungeon visible beside the inventory. Item
    # enchantments such as +1/+3 therefore appear in the normalized map rows,
    # but they are menu text, not closed-door terrain; remembering them as
    # doors would exclude real wall cells from hidden-passage searches later.
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    depth = 1
    before = set(agent.policy.explorer.memory.level(depth).doors)

    assert act(agent, SIDE_BY_SIDE_EAT_LISTING) == ["Escape"]

    after = agent.policy.explorer.memory.level(depth).doors
    assert set(after) == before


def test_floor_corpse_offer_is_declined_before_the_probed_inventory_food():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry", turn=13)) == ["e"]
    floor_offer = frame(
        message="There is a giant rat corpse here; eat it? [ynq] (n)",
        condition="Hungry",
    )
    # Harness patched5-r2 reached this exact frame and then spent 100 captures
    # in prompt_decision: the eat command asks about floor food before the
    # inventory bracket. Declining is what preserves the conservative food
    # contract while still reaching the probed food-ration letter.
    assert act(agent, floor_offer) == ["n"]
    assert agent.last_progress_decision.intent == "decline_floor_food"
    assert act(agent, EAT_PROMPT) == ["a"]
    assert agent.last_progress_decision.intent == "eat_select"


def test_generic_yes_no_prompt_is_not_answered_as_floor_food():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry", turn=13)) == ["e"]
    generic = frame(
        message="A mysterious force asks; proceed? [yn] (n)",
        condition="Hungry",
    )
    keys = act(agent, generic)
    assert keys != ["n"]
    assert agent.last_progress_decision.intent != "decline_floor_food"


def test_compact_inventory_ranges_are_expanded_for_eat_prompt():
    agent = brain()
    assert act(agent, frame(condition="Hungry")) == ["i"]
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert act(agent, frame(condition="Hungry", turn=13)) == ["e"]
    compact = frame(
        message="What do you want to eat? [a-cp or ?*]", condition=""
    )
    assert act(agent, compact) == ["a"]
    assert agent.last_progress_decision.intent == "eat_select"


def test_low_hp_probes_inventory_then_quaffs_only_visible_healing_potion():
    agent = brain()
    low = frame(hp="3(10)")
    assert act(agent, low) == ["i"]
    assert agent.last_progress_decision.intent == "open_inventory"
    assert act(agent, HEALING_LISTING) == ["Escape"]
    assert act(agent, frame(hp="3(10)", turn=13)) == ["q"]
    assert agent.last_progress_decision.intent == "quaff_start"
    assert act(agent, DRINK_PROMPT) == ["a"]
    assert agent.last_progress_decision.intent == "quaff_select"


def test_adjacent_non_pet_target_uses_probed_projectile_and_reuses_it():
    agent = brain()
    contact = frame({"k": "o"}, turn=20)
    assert act(agent, contact) == ["i"]
    assert agent.last_progress_decision.intent == "open_inventory"
    assert act(agent, DART_LISTING) == ["Escape"]
    assert act(agent, frame({"k": "o"}, turn=20)) == ["t"]
    assert agent.last_progress_decision.intent == "throw_start"
    assert act(agent, THROW_PROMPT) == ["b"]
    assert agent.last_progress_decision.intent == "throw_select"
    assert act(agent, THROW_DIRECTION_PROMPT) == ["k"]
    assert agent.last_progress_decision.intent == "throw_direction"
    assert act(agent, frame({"k": "o"}, turn=21)) == ["t"]
    assert agent.last_progress_decision.intent == "throw_start"


def test_projectile_probe_with_no_throwable_uses_the_normal_reprobe_window():
    # Harness baseline 2026-12-28: a carried food ration made the no-use
    # inventory cooldown fall to 6 turns, so every weak melee target reopened
    # and closed the menu several times per short corridor. Food being present
    # is irrelevant when the unmet need was a projectile.
    agent = brain()
    contact = frame({"k": "o"}, turn=20)
    assert act(agent, contact) == ["i"]
    assert act(agent, EAT_LISTING) == ["Escape"]
    assert act(agent, contact) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"
    later = frame({"k": "o"}, turn=27)
    assert act(agent, later) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_low_hp_healing_reuse_precedes_projectile_reuse():
    agent = brain()
    contact = frame({"k": "o"}, turn=20)
    assert act(agent, contact) == ["i"]
    assert act(agent, DART_AND_HEALING_LISTING) == ["Escape"]
    assert act(agent, frame({"k": "o"}, turn=20)) == ["t"]
    assert act(agent, THROW_PROMPT) == ["b"]
    assert act(agent, THROW_DIRECTION_PROMPT) == ["k"]
    hurt = frame({"k": "o"}, hp="3(10)", turn=21)
    assert act(agent, hurt) == ["q"]
    assert agent.last_progress_decision.intent == "quaff_start"
    drink = frame({"k": "o"}, hp="3(10)", message="What do you want to drink? [abc or ?*]", condition="")
    assert act(agent, drink) == ["c"]
    assert agent.last_progress_decision.intent == "quaff_select"


def test_projectile_is_not_thrown_at_pet_shaped_or_passive_risk_glyphs():
    for glyph in ("d", "f", "u", "e", "c"):
        agent = brain()
        assert act(agent, frame({"k": glyph}, hp="16(16)")) != ["t"]


def test_hostile_pet_shaped_glyph_engages_after_visible_attack_evidence():
    agent = brain()
    text = frame({"k": "d", "n": "#"}, message="The jackal bites!")
    assert act_after_noitem_probe(agent, text) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_hostile_pet_shaped_glyph_engages_after_visible_attack_miss():
    # Harness x saw repeated "The jackal misses!" evidence. A miss is still an
    # attack: treating the glyph as an ordinary pet-shaped obstacle leaves the
    # hero retreating from a hostile jackal whenever another route exists.
    agent = brain()
    text = frame({"k": "d", "h": "."}, message="The jackal misses!")
    assert act_after_noitem_probe(agent, text) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_named_attacker_is_engaged_as_the_only_adjacent_creature():
    # 2000-turn harness run b met a garter snake (`S`) on Dlvl5. Snake species
    # are not in the small pet-shaped lookup, but a named melee attack plus
    # exactly one adjacent visible creature still identifies the attacker
    # without guessing among several creatures.
    agent = brain()
    text = frame({"k": "S", "h": "."}, message="The garter snake bites!")
    assert act_after_noitem_probe(agent, text) == ["k"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_jackal_evidence_does_not_condemn_the_pet_dog_elsewhere():
    # Post-combat harness runs r/s/u spent dozens of turns bumping the hero's
    # own little dog: one jackal attack marked every `d` on the level hostile,
    # even though the glyph is shared by jackals, foxes, and pet dogs. Positional
    # evidence may justify the attacker, but it must not make a pet elsewhere
    # preempt an ordinary safe step.
    agent = brain()
    hostile = frame({"k": "d", "n": "#"}, message="The jackal bites!", turn=20)
    assert act_after_noitem_probe(agent, hostile) == ["k"]

    pet = frame({"l": "d", "h": "."}, turn=21)
    assert act_after_noitem_probe(agent, pet) == ["h"]
    assert agent.last_progress_decision.intent == "retreat_step"


def test_ambiguous_pet_shaped_attack_still_defers_food_pickup():
    # When the pet and a jackal are adjacent together, two `d` glyphs make the
    # attacker's coordinate ambiguous. Positional targeting must stay
    # conservative, but the attack message itself is unambiguous evidence of
    # contact pressure: spending that turn walking onto food is not reviewed.
    agent = brain()
    text = frame(
        {"k": "d", "j": "d", "l": "%", "h": "."},
        message="The jackal bites!",
        condition="Hungry",
    )
    assert act_after_noitem_probe(agent, text) == ["h"]
    assert agent.last_progress_decision.intent == "retreat_step"


@pytest.mark.parametrize("message", ["It hits!", "It misses!"])
def test_invisible_attacker_is_engaged_after_visible_attack_evidence(message):
    # Final harness 977166b run m: adjacent "I" markers hit the hero for
    # dozens of turns while the resolver treated them as unreviewed glyphs,
    # waited at full HP, then prayed at 3 HP and died to an invisible goblin.
    # A capital-It hit or miss is visible evidence that the unseen creature is
    # hostile; the ordinary bump remains NetHack's reviewed peaceful surface.
    agent = brain()
    text = frame({"l": "I"}, message=message)
    assert act_after_noitem_probe(agent, text) == ["l"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_invisible_attacker_bumps_even_when_a_projectile_is_probed():
    # ``I`` is only the last known position of an unseen monster. The throw
    # continuation requires a visible target and cannot validate it, so attack
    # evidence must select the ordinary bump path even when darts are carried.
    agent = brain()
    contact = frame({"k": "o"}, turn=20)
    assert act(agent, contact) == ["i"]
    assert act(agent, DART_LISTING) == ["Escape"]

    invisible = frame({"l": "I"}, message="It hits!", turn=21)
    assert act(agent, invisible) == ["l"]
    assert agent.last_progress_decision.intent == "bump_creature"


def test_hostile_pet_shaped_glyph_can_use_a_probed_projectile():
    agent = brain()
    contact = frame({"k": "d"}, message="The jackal bites!", turn=20)
    assert act(agent, contact) == ["i"]
    assert act(agent, DART_LISTING) == ["Escape"]
    assert act(agent, frame({"k": "d"}, turn=20)) == ["t"]
    prompt = frame({"k": "d"}, message="What do you want to throw? [ab or ?*]", condition="")
    assert act(agent, prompt) == ["b"]
    direction = frame({"k": "d"}, message="In what direction?", condition="")
    assert act(agent, direction) == ["k"]
    assert agent.last_progress_decision.intent == "throw_direction"


def test_visible_comestible_is_collected_before_generic_exploration_even_near_a_pet():
    agent = brain()
    text = frame({"k": "d", "l": "%"})
    assert act(agent, text) == ["l"]
    assert agent.last_progress_decision.intent == "food_item_step"


def test_weak_after_initial_prayer_timeout_uses_one_reviewed_prayer():
    agent = brain()
    weak = frame({"n": "#"}, condition="Weak", hp="16(16)", turn=900)
    assert act(agent, weak) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, weak) == ["#"]
    assert agent.last_progress_decision.intent == "status_recovery"


def test_weak_before_initial_prayer_timeout_still_searches_for_food():
    agent = brain()
    weak = frame({"n": "#"}, condition="Weak", hp="16(16)", turn=250)
    assert act(agent, weak) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, weak) == ["n"]
    assert agent.last_progress_decision.intent == "explore_step"


def test_visible_food_still_wins_over_hunger_prayer():
    agent = brain()
    weak = frame({"l": "%"}, condition="Weak", hp="16(16)", turn=900)
    assert act(agent, weak) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, weak) == ["l"]
    assert agent.last_progress_decision.intent == "food_item_step"


def test_imminent_low_hp_prayer_after_no_healing_probe():
    agent = brain()
    critical = frame(hp="2(16)", turn=80)
    assert act(agent, critical) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, critical) == ["#"]
    assert agent.last_progress_decision.intent == "status_recovery"


def test_noncritical_low_hp_does_not_spend_prayer():
    agent = brain()
    low = frame(hp="4(16)", turn=80)
    assert act(agent, low) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    keys = act(agent, low)
    assert keys != ["#"]
    assert agent.last_progress_decision.intent != "status_recovery"


def test_food_emergency_without_food_moves_toward_visible_comestible():
    agent = brain()
    weak = frame({"l": "%"}, condition="Weak")
    assert act(agent, weak) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, weak) == ["l"]
    assert agent.last_progress_decision.intent == "food_item_step"


def test_food_emergency_without_food_explores_instead_of_waiting():
    agent = brain()
    weak = frame({"n": "#"}, condition="Weak")
    assert act(agent, weak) == ["i"]
    assert act(agent, CORPSE_LISTING) == ["Escape"]
    assert act(agent, weak) == ["n"]
    assert agent.last_progress_decision.intent == "explore_step"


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


def test_wrapped_statement_pager_is_advanced_in_production_loop():
    agent = brain()
    rows = frame(message='You read: "When ? ?ier??r drops in on you, you wil| |c ?empt?c to hit the').splitlines()
    rows[1] = 'ceilin?!".--More--'
    keys = act(agent, "\n".join(rows))
    assert keys == [" "]
    assert agent.last_progress_decision.intent == "advance_message"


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
