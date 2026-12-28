from __future__ import annotations

import unittest

from docich.actions import Action
from docich.nethack_exploration import (
    DOMESTIC_PET_GLYPHS,
    ExplorationStep,
    NethackExplorer,
    ITEM_GLYPHS,
    PASSABLE,
)
from docich.nethack_observation import normalize_tty
from docich.nethack_progress import NethackProgressResolver
from docich.nethack_policy import (
    NethackLayeredPolicy,
    PolicyDecision,
    REST_EMERGENCY_INTENTS,
    REST_HOLD_INTENTS,
    STEP_OUT_INTENTS,
    assert_p3b_safe,
    assert_step_out_safe,
    assert_rest_safe,
    rest_action_for_hold,
    step_out_of_hold,
)


def obs_rows(map_rows: tuple[str, ...], *, hp="10(10)", condition="", turn=12):
    text = (
        "msg\n"
        + "\n".join(map_rows)
        + "\n"
        + f"Dlvl:2 HP:{hp} Pw:4(4) AC:5 Exp:2\n"
        + f"T:{turn} {condition}\n"
    )
    # Real NetHack TTY uses 80 columns. Keep the status line intact here;
    # shrinking cols for a compact map would truncate HP/condition evidence.
    return normalize_tty(text, cols=80, rows=len(map_rows) + 3)


def obs(map_rows: tuple[str, str], *, hp="10(10)", condition="", turn=12):
    return obs_rows(map_rows, hp=hp, condition=condition, turn=turn)


class TestNethackExplorer(unittest.TestCase):
    def test_item_tile_is_not_targeted_again_after_the_first_step_onto_it(self) -> None:
        # Harness val5-b 2026-12-25: adjacent goblin corpses (autopickup-
        # excluded, so never lifted) lured the hero back and forth through
        # x=15 rows 6-11 for hundreds of turns. A tile already stepped onto
        # has nothing acquirable left: either autopickup took the item or the
        # configuration refuses it permanently.
        observation = obs(("###@%      ", "           "))
        explorer = NethackExplorer()
        step = explorer.plan_item_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        again = explorer.plan_item_step(observation)
        self.assertIsNone(again)

    def test_step_is_only_onto_visible_passable_cardinal_cell(self) -> None:
        observation = obs(("###@.      ", "           "))
        step = NethackExplorer().plan_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertIn(step.key, {"h", "j", "k", "l"})
        self.assertIn(step.target_glyph, PASSABLE)
        self.assertEqual(step.source, observation.player)

    def test_creature_item_trap_door_and_unknown_are_never_targets(self) -> None:
        # Player has a single safe left corridor. Right/vertical neighbors are
        # creature/item/unknown; the visible trap/door are also non-passable.
        observation = obs(("#@d!+^     ", "            "))
        step = NethackExplorer().plan_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "h")
        self.assertEqual(step.target_glyph, "#")
        self.assertNotIn(step.target_glyph, {"d", "!", "+", "^", " "})

    def test_no_safe_neighbor_returns_none(self) -> None:
        observation = obs(("d@!+^      ", "            "))
        self.assertIsNone(NethackExplorer().plan_step(observation))

    def test_boxed_in_by_a_floor_item_gets_one_unblock_step(self) -> None:
        # Live 2026-12-02: boulder west, potion east, corridor continues east.
        # Strict planning must still refuse the item, but the bounded unblock
        # step walks onto it instead of resting at full HP forever.
        observation = obs(("`@!########", "           "))
        self.assertIsNone(NethackExplorer().plan_step(observation))
        step = NethackExplorer().plan_unblock_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        self.assertEqual(step.target_glyph, "!")

    def test_unblock_step_is_not_used_when_a_normal_route_exists(self) -> None:
        observation = obs(("`@.########", "           "))
        self.assertIsNotNone(NethackExplorer().plan_step(observation))
        self.assertIsNone(NethackExplorer().plan_unblock_step(observation))

    def test_unblock_step_never_targets_a_door_or_boulder(self) -> None:
        # '+' is both a closed door and a spellbook, and '`' is a boulder.
        self.assertIsNone(
            NethackExplorer().plan_unblock_step(obs(("`@+########", "           ")))
        )
        self.assertIsNone(
            NethackExplorer().plan_unblock_step(obs(("`@`########", "           ")))
        )

    def test_unblock_step_respects_a_refused_direction(self) -> None:
        observation = obs(("`@!########", "           "))
        explorer = NethackExplorer()
        explorer.blocked_steps.add((observation.player, "l"))
        self.assertIsNone(explorer.plan_unblock_step(observation))

    def test_item_step_targets_adjacent_comestible_directly(self) -> None:
        observation = obs(("###@%      ", "           "))
        step = NethackExplorer().plan_item_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        self.assertEqual(step.target_glyph, "%")

    def test_item_step_routes_through_passable_floor_but_not_through_item(self) -> None:
        observation = obs(("#@.%#      ", "           "))
        step = NethackExplorer().plan_item_step(observation)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        self.assertEqual(step.target_glyph, ".")
        direct = NethackExplorer().plan_item_step(obs(("#@%#       ", "           ")))
        self.assertIsNotNone(direct)
        assert direct is not None
        self.assertEqual(direct.target_glyph, "%")
        unreachable = obs(("#@-%       ", "           "))
        self.assertIsNone(NethackExplorer().plan_item_step(unreachable))

    def test_item_step_respects_a_refused_direction(self) -> None:
        observation = obs(("###@%      ", "           "))
        explorer = NethackExplorer()
        explorer.blocked_steps.add((observation.player, "l"))
        self.assertIsNone(explorer.plan_item_step(observation))

    def test_pet_shaped_blocker_is_used_only_when_it_protects_fresh_coverage(self) -> None:
        observation = obs(("#@d..      ", "            "))
        explorer = NethackExplorer()
        depth = observation.vitals.dungeon_level
        assert depth is not None
        assert observation.player is not None
        backward = (observation.player[0] - 1, observation.player[1])
        explorer.memory.level(depth).visits[backward] = 4
        step = explorer.plan_step(observation, movable_glyphs=DOMESTIC_PET_GLYPHS)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        self.assertEqual(step.target_glyph, "d")
        strict = NethackExplorer()
        strict.memory.level(depth).visits[backward] = 4
        strict_step = strict.plan_step(observation)
        self.assertIsNotNone(strict_step)
        assert strict_step is not None
        self.assertEqual(strict_step.key, "h")

    def test_policy_uses_a_floor_item_route_when_it_protects_fresh_coverage(self) -> None:
        # Harness review-candidate-b oscillated west/east at a corridor item:
        # the strict graph always had the backward tile, so the existing
        # last-resort unblock path never activated even though the explorer
        # already knows how to compare item-crossing routes safely.
        observation = obs(("#@)#      ", "           "))
        policy = NethackLayeredPolicy()
        depth = observation.vitals.dungeon_level
        assert depth is not None
        policy.explorer.memory.level(depth).visits[(0, 0)] = 4

        decision = policy.decide(observation)

        self.assertEqual(decision.intent, "unblock_step")
        self.assertEqual([action.text for action in decision.actions], ["l"])

    def test_floor_item_route_is_used_when_it_protects_fresh_coverage(self) -> None:
        observation = obs(("#@)..      ", "            "))
        explorer = NethackExplorer()
        depth = observation.vitals.dungeon_level
        assert depth is not None
        assert observation.player is not None
        backward = (observation.player[0] - 1, observation.player[1])
        explorer.memory.level(depth).visits[backward] = 4
        step = explorer.plan_step(observation, movable_glyphs=ITEM_GLYPHS)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")
        self.assertEqual(step.target_glyph, ")")
        strict = NethackExplorer()
        strict.memory.level(depth).visits[backward] = 4
        strict_step = strict.plan_step(observation)
        self.assertIsNotNone(strict_step)
        assert strict_step is not None
        self.assertEqual(strict_step.key, "h")

    def test_exploration_does_not_immediately_reverse_when_forward_exists(self) -> None:
        # Harness baselines spent 26-34% of movement keys in exact two-step
        # backtracks. The corridor shape alone cannot distinguish "the way
        # ahead was already visited" from "the tile I just came from is the
        # better target", so least-visited tie-breaking kept undoing the last
        # swap/step instead of crossing the corridor.
        explorer = NethackExplorer()
        before = obs((".@...      ", "           "))
        explorer.plan_step(before)
        depth = before.vitals.dungeon_level
        assert depth is not None
        memory = explorer.memory.level(depth)
        # Simulate the step east having been taken, then make the forward
        # tile more heavily visited than the backward tile. Pure visit-ordering
        # chooses the immediate reversal; the anti-backtrack tie-break must not.
        memory.visits[(3, 0)] = 5
        row = list(".....      ")
        row[1] = "."
        row[2] = "@"
        current = obs(("".join(row), "           "))
        step = explorer.plan_step(current)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "l")

    def test_backtrack_bias_expires_after_a_nonmovement_turn(self) -> None:
        explorer = NethackExplorer()
        explorer.plan_step(obs((".@...      ", "           ")))
        row = list(".....      ")
        row[1] = "."
        row[2] = "@"
        current = obs(("".join(row), "           "))
        depth = current.vitals.dungeon_level
        assert depth is not None
        memory = explorer.memory.level(depth)
        memory.visits[(3, 0)] = 5
        explorer.plan_step(current)
        # A melee round, search, rest or prompt can consume turns without
        # moving. The one-step backtrack bias must not become a permanent
        # repulsion from the tile behind the hero.
        explorer._travel_target = None
        later = obs(("".join(row), "           "), turn=13)
        step = explorer.plan_step(later)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "h")

    def test_retained_target_uses_a_short_reverse_route_instead_of_a_long_loop(self) -> None:
        # Devin review on #8724: after stepping east onto food in a ring
        # corridor, the retained destination can be two steps back west while
        # the non-reverse route around the ring is eleven steps. The bounded
        # anti-backtrack bias must not convert target persistence into a large
        # detour.
        current = obs_rows((
            "##@##      ",
            "#   #      ",
            "#   #      ",
            "#####      ",
        ), turn=20)
        explorer = NethackExplorer()
        depth = current.vitals.dungeon_level
        assert depth is not None
        memory = explorer.memory.level(depth)
        memory.last_move_key = "l"
        memory.last_move_turn = 20
        explorer._travel_target = (depth, (1, 0))

        step = explorer.plan_step(current)

        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.destination, (1, 0))
        self.assertEqual(step.key, "h")

    def test_progress_observation_ages_movement_even_when_exploration_is_paused(self) -> None:
        # The base policy does not call the explorer while confusion/rest
        # handling holds the hero. If the movement edge is only inferred by
        # the next exploration call, a several-turn-old step is mislabeled as
        # "just now" and the reverse direction stays suppressed.
        explorer = NethackExplorer()
        resolver = NethackProgressResolver()
        before = obs((".@...      ", "           "), turn=9)
        explorer.plan_step(before)
        moved_rows = ("..@..      ", "           ")
        moved = obs(moved_rows, turn=10, condition="Conf")
        resolver.observe(moved, explorer)
        waiting = obs(moved_rows, turn=11, condition="Conf")
        resolver.observe(waiting, explorer)

        depth = before.vitals.dungeon_level
        assert depth is not None
        memory = explorer.memory.level(depth)
        memory.visits[(3, 0)] = 5
        explorer._travel_target = None
        recovered = obs(moved_rows, turn=12)

        step = explorer.plan_step(recovered)

        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "h")

    def test_exploration_may_reverse_when_it_is_the_only_route(self) -> None:
        explorer = NethackExplorer()
        before = obs(("...        ", "           "))
        explorer.plan_step(before)
        row = list("...        ")
        row[1] = "."
        row[2] = "@"
        current = obs(("".join(row), "           "))
        step = explorer.plan_step(current)
        self.assertIsNotNone(step)
        assert step is not None
        self.assertEqual(step.key, "h")

    def test_visit_memory_changes_tie_breaking(self) -> None:
        explorer = NethackExplorer()
        first = obs(("..@..      ", "            "))
        step1 = explorer.plan_step(first)
        self.assertIsNotNone(step1)
        assert step1 is not None
        # Simulate that the chosen cell became the next player location while
        # the same visible corridor remains.
        row = list(".....      ")
        row[step1.target[0]] = "@"
        second = obs(("".join(row), "            "))
        explorer.plan_step(second)
        depth = second.vitals.dungeon_level
        assert depth is not None
        memory = explorer.memory.level(depth)
        self.assertGreaterEqual(memory.visits.get(step1.target, 0), 1)


class TestP3bPolicy(unittest.TestCase):
    def test_normal_state_can_emit_one_reviewed_exploration_step(self) -> None:
        decision = NethackLayeredPolicy().decide(obs(("###@.      ", "            ")))
        self.assertEqual(decision.intent, "explore_step")
        self.assertEqual(len(decision.actions), 1)
        self.assertIn(decision.actions[0].text, {"h", "j", "k", "l"})
        assert_p3b_safe(decision)

    def test_low_hp_and_impairment_hold_position(self) -> None:
        low = NethackLayeredPolicy().decide(
            obs(("###@.      ", "            "), hp="4(10)")
        )
        self.assertEqual(low.intent, "hold_low_hp")
        self.assertEqual(low.actions, ())

        blind = NethackLayeredPolicy().decide(
            obs(("###@.      ", "            "), condition="Blind")
        )
        self.assertEqual(blind.intent, "hold_impaired")
        self.assertEqual(blind.actions, ())

    def test_adjacent_creature_still_blocks_explorer(self) -> None:
        decision = NethackLayeredPolicy().decide(obs(("##@d.      ", "            ")))
        self.assertEqual(decision.intent, "assess_contact")
        self.assertEqual(decision.actions, ())

    def test_p3b_guard_rejects_attack_or_item_key(self) -> None:
        for key in ("Q", "S", "!", "F"):
            with self.subTest(key=key):
                bad = PolicyDecision(
                    layer="midlevel",
                    intent="explore_step",
                    reason="bad",
                    actions=(Action(type="text", text=key),),
                )
                with self.assertRaises(RuntimeError):
                    assert_p3b_safe(bad)


class TestRestOnStalledHold(unittest.TestCase):
    """A no-action policy decision must become one explicit wait turn."""

    FREE = ("###@.      ", "            ")

    def _decide(self, map_rows, **kw):
        observation = obs(map_rows, **kw)
        return observation, NethackLayeredPolicy().decide(observation)

    def test_each_safe_stalled_hold_gets_exactly_one_rest_key(self):
        cases = {
            "hold_low_hp": (self.FREE, {"hp": "4(10)"}),
            "hold_impaired": (self.FREE, {"condition": "Blind"}),
            # hero boxed in by walls: the planner has no cardinal step
            "exploration_blocked": (("#-@-#      ", "-----       "), {}),
        }
        self.assertEqual(set(cases), set(REST_HOLD_INTENTS))
        for intent, (rows, kw) in cases.items():
            with self.subTest(intent=intent):
                observation, decision = self._decide(rows, **kw)
                self.assertEqual(decision.intent, intent)
                self.assertEqual(decision.actions, ())  # the policy's own decision is unchanged
                assert_p3b_safe(decision)
                action = rest_action_for_hold(decision, observation)
                self.assertEqual((action.type, action.text), ("text", "."))
                assert_rest_safe([action])

    def test_visible_creature_contact_may_still_spend_one_wait_turn(self):
        # owner decision 2026-09-23: `.` はどんな時でも可。resolver は
        # 退避 -> 通常接触 -> `.` の順を維持するので、rest だけが許可される。
        rows = ("##@d.      ", "            ")
        cases = {
            "assess_contact": {},
            "hold_low_hp": {"hp": "4(10)"},
            "hold_impaired": {"condition": "Blind"},
            "seek_food": {"condition": "Hungry"},
        }
        for intent, kw in cases.items():
            with self.subTest(intent=intent):
                observation, decision = self._decide(rows, **kw)
                self.assertEqual(decision.intent, intent)
                action = rest_action_for_hold(decision, observation)
                self.assertIsNotNone(action)
                self.assertEqual(action.text, ".")
                assert_rest_safe([action])

    def test_feline_is_contact_and_still_may_rest(self):
        # f is always feline under default symbols; { is the fountain.
        observation, decision = self._decide(("#-@f#      ", "-----       "))
        self.assertEqual(decision.intent, "assess_contact")
        action = rest_action_for_hold(decision, observation)
        self.assertIsNotNone(action)
        self.assertEqual(action.text, ".")

    def test_no_rest_when_the_policy_already_has_its_own_action(self):
        observation, decision = self._decide(self.FREE)
        self.assertEqual(decision.intent, "explore_step")
        self.assertTrue(decision.actions)
        self.assertIsNone(rest_action_for_hold(decision, observation))

    def test_no_action_states_including_hunger_tiers_may_rest(self):
        # owner decision 2026-09-23: Hungry / Fainting でも完全なframeなら `.`。
        for kw in ({"condition": "Hungry"}, {"condition": "Fainting"}):
            with self.subTest(kw=kw):
                observation, decision = self._decide(self.FREE, **kw)
                self.assertEqual(decision.actions, ())
                action = rest_action_for_hold(decision, observation)
                self.assertIsNotNone(action)
                self.assertEqual(action.text, ".")
                assert_rest_safe([action])

    def test_critical_hp_emergency_waits_a_turn_rather_than_freeze(self):
        # No strategist is configured, so "requires a recovery plan" means "no
        # action at all" -- and on a turn-based game that is a permanent stop.
        self.assertEqual(REST_EMERGENCY_INTENTS, frozenset({"survival_emergency"}))
        observation, decision = self._decide(self.FREE, hp="2(10)")
        self.assertEqual(decision.intent, "survival_emergency")
        self.assertTrue(decision.requires_llm)
        self.assertEqual(decision.actions, ())  # the policy itself is unchanged
        action = rest_action_for_hold(decision, observation)
        self.assertEqual((action.type, action.text), ("text", "."))
        assert_rest_safe([action])

    def test_severe_status_uses_reviewed_recovery_when_safe(self):
        for condition in ("Sick", "FoodPois", "Ill", "Slime", "Strngl"):
            with self.subTest(condition=condition):
                observation, decision = self._decide(self.FREE, condition=condition)
                self.assertEqual(decision.intent, "status_recovery")
                self.assertTrue(decision.requires_llm)
                self.assertEqual([a.text for a in decision.actions], ["#"])
                self.assertIsNone(rest_action_for_hold(decision, observation))

    def test_a_critical_hero_may_wait_even_beside_a_creature(self):
        # owner decision 2026-09-23: 退避/接触を試した後の最後の手段として
        # `.` を送れる（resolver 側が順序を維持する）。
        observation, decision = self._decide(
            ("##@d.      ", "            "), hp="2(10)"
        )
        self.assertEqual(decision.intent, "survival_emergency")
        self.assertIn(decision.intent, REST_EMERGENCY_INTENTS)
        self.assertEqual(rest_action_for_hold(decision, observation).text, ".")

        # A severe status is treated the same beside a creature (issue #759):
        # it offers the reviewed prayer, never a generic rest.
        sick_observation, sick_decision = self._decide(
            ("##@d.      ", "            "), condition="Sick"
        )
        self.assertEqual(sick_decision.intent, "status_recovery")
        self.assertNotIn(sick_decision.intent, REST_EMERGENCY_INTENTS)
        self.assertEqual([a.text for a in sick_decision.actions], ["#"])
        self.assertIsNone(rest_action_for_hold(sick_decision, sick_observation))

    def test_no_rest_on_a_prompt_or_without_a_visible_player(self):
        observation = obs(self.FREE)
        hold = PolicyDecision("midlevel", "exploration_blocked", "blocked")
        self.assertEqual(rest_action_for_hold(hold, observation).text, ".")

        no_player = obs(("### .      ", "            "))
        self.assertIsNone(no_player.player)
        self.assertIsNone(rest_action_for_hold(hold, no_player))  # inspect_screen territory

        more = normalize_tty("Message --More--\n###@.\n.....\nDlvl:2 HP:10(10) Pw:4(4) AC:5 Exp:2\nT:12\n", cols=80, rows=5)
        self.assertEqual(more.prompt, "more")
        self.assertIsNone(rest_action_for_hold(hold, more))

    def test_rest_depends_on_the_frame_not_on_the_intent_or_layer(self):
        # owner decision 2026-09-23: intent/layer/requires_llm は rest の
        # 条件ではない。frame 完全性と「既に自分のactionがあるか」だけ。
        observation = obs(self.FREE)
        cases = (
            (PolicyDecision("midlevel", "exploration_blocked", "x"), True),
            (PolicyDecision("strategic", "survival_emergency", "x"), True),
            (PolicyDecision("midlevel", "hold_low_hp", "x"), True),
            (PolicyDecision("tactical", "exploration_blocked", "x"), True),
            (PolicyDecision("strategic", "exploration_blocked", "x"), True),
            (PolicyDecision("strategic", "food_emergency", "x", requires_llm=True), True),
            (PolicyDecision("strategic", "status_emergency", "x", requires_llm=True), True),
            (PolicyDecision("midlevel", "survival_emergency", "x"), True),
            (PolicyDecision("midlevel", "exploration_blocked", "x", requires_llm=True), True),
            (PolicyDecision("midlevel", "inspect_screen", "x"), True),
            (PolicyDecision("midlevel", "advance_message", "x"), True),
            (PolicyDecision("midlevel", "assess_contact", "x"), True),
            (PolicyDecision("midlevel", "exploration_blocked", "x", actions=(Action(type="text", text="h"),)), False),
        )
        for decision, qualifies in cases:
            with self.subTest(decision=decision):
                action = rest_action_for_hold(decision, observation)
                if qualifies:
                    self.assertIsNotNone(action)
                    self.assertEqual(action.text, ".")
                else:
                    self.assertIsNone(action)

    def test_rest_guard_accepts_only_a_single_dot(self):
        assert_rest_safe([Action(type="text", text=".")])
        for bad in (
            [],
            [Action(type="text", text="s")],
            [Action(type="text", text="h")],
            [Action(type="text", text=" ")],
            [Action(type="text", text="..")],
            [Action(type="key", key="Enter")],
            [Action(type="text", text="."), Action(type="text", text=".")],
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(RuntimeError):
                    assert_rest_safe(bad)


class TestStepOutOfDeadlock(unittest.TestCase):
    """A creature contact must not leave a turn-based game without input."""

    FREE_ROWS = ("##@d.      ", "...........")

    def _decide(self, map_rows, **kw):
        observation = obs(map_rows, **kw)
        policy = NethackLayeredPolicy()
        return observation, policy.decide(observation), policy

    def test_every_reviewed_contact_tries_a_safe_step_before_rest(self):
        rows = ("##@d.      ", "...........")
        cases = {
            "assess_contact": {},
            "hold_low_hp": {"hp": "4(10)"},
            "seek_food": {"condition": "Hungry"},
            "survival_emergency": {"hp": "2(10)"},
        }
        for intent, kw in cases.items():
            with self.subTest(intent=intent):
                observation, decision, policy = self._decide(rows, **kw)
                self.assertEqual(decision.intent, intent)
                # The resolver prefers this step; the explicit dot is only the
                # fallback after retreat/contact are exhausted (owner decision
                # 2026-09-23 made that fallback available in every state).
                action = step_out_of_hold(decision, observation, policy.explorer)
                self.assertIsNotNone(action)
                self.assertIn(action.text, {"h", "j", "k", "l"})
                assert_step_out_safe([action])
                rest = rest_action_for_hold(decision, observation)
                self.assertIsNotNone(rest)
                self.assertEqual(rest.text, ".")
                assert_rest_safe([rest])

    def test_severe_status_uses_the_reviewed_prayer_beside_a_creature(self):
        rows = ("##@d.      ", "...........")
        for condition in ("Sick", "FoodPois", "Ill", "Slime", "Strngl"):
            with self.subTest(condition=condition):
                observation, decision, policy = self._decide(rows, condition=condition)
                self.assertEqual(decision.intent, "status_recovery")
                self.assertTrue(decision.requires_llm)
                self.assertNotIn(decision.intent, REST_EMERGENCY_INTENTS)
                self.assertNotIn(decision.intent, STEP_OUT_INTENTS)
                # A severe status is never a movement decision beside a
                # creature (issue #759 keeps threat avoidance separate)...
                self.assertIsNone(step_out_of_hold(decision, observation, policy.explorer))
                # ...and never a generic rest: the reviewed prayer carries its
                # own action.
                self.assertIsNone(rest_action_for_hold(decision, observation))

    def test_no_step_is_invented_when_nothing_safe_is_reachable(self):
        # Walls on every side but the creature: no safe step exists, so the
        # resolver remains fail-closed rather than inventing a risky action.
        observation, decision, policy = self._decide(("-d@-       ", "-----------"), hp="4(10)")
        # no safe step may be invented ...
        self.assertIsNone(step_out_of_hold(decision, observation, policy.explorer))
        # ... but an explicit wait turn is always available on a complete frame
        rest = rest_action_for_hold(decision, observation)
        self.assertIsNotNone(rest)
        self.assertEqual(rest.text, ".")

    def test_food_emergency_is_never_stepped_out_of_but_may_rest(self):
        rows = ("##@d.      ", "...........")
        observation, decision, policy = self._decide(rows, condition="Fainting")
        self.assertEqual(decision.intent, "food_emergency")
        # moving cannot help hunger ...
        self.assertIsNone(step_out_of_hold(decision, observation, policy.explorer))
        self.assertNotIn("food_emergency", STEP_OUT_INTENTS)
        self.assertNotIn("inspect_screen", STEP_OUT_INTENTS)
        # ... but the wait itself is allowed (owner decision 2026-09-23)
        rest = rest_action_for_hold(decision, observation)
        self.assertIsNotNone(rest)
        self.assertEqual(rest.text, ".")

    def test_every_hunger_tier_rests_one_turn_on_a_complete_frame(self):
        free = ("###@.      ", "            ")
        for condition in ("Hungry", "Weak", "Fainting", "Fainted", "Starved"):
            with self.subTest(condition=condition):
                observation, decision, _ = self._decide(free, condition=condition)
                self.assertEqual(decision.actions, ())
                rest = rest_action_for_hold(decision, observation)
                self.assertIsNotNone(rest)
                self.assertEqual(rest.text, ".")
                assert_rest_safe([rest])

    def test_a_decision_that_already_acts_is_left_alone(self):
        observation, decision, policy = self._decide(("###@.      ", "           "))
        self.assertEqual(decision.intent, "explore_step")
        self.assertIsNone(step_out_of_hold(decision, observation, policy.explorer))

    def test_a_prompt_or_missing_player_never_gets_a_step(self):
        policy = NethackLayeredPolicy()
        hold = PolicyDecision("midlevel", "assess_contact", "x")
        more = normalize_tty("Really? --More--\n###@.\n.....\nDlvl:2 HP:10(10) Pw:4(4) AC:5 Exp:2\nT:12\n", cols=80, rows=5)
        self.assertIsNone(step_out_of_hold(hold, more, policy.explorer))
        no_player = obs(("### .      ", "           "))
        self.assertIsNone(step_out_of_hold(hold, no_player, policy.explorer))

    def test_the_guards_do_not_rely_on_the_explorer_being_careful(self):
        # The explorer happens to refuse prompts itself, so pass one that does
        # not: this function must still never move on a prompt, without a
        # player, for a decision that already acts, or for an excluded intent.
        class EagerExplorer:
            def plan_step(self, obs):
                return ExplorationStep(
                    key="l", source=(0, 0), target=(1, 0), target_glyph=".", reason="eager"
                )

        eager = EagerExplorer()
        hold = PolicyDecision("midlevel", "assess_contact", "x")
        free = obs(self.FREE_ROWS)
        # Stub's right key actually targets a creature: independently rejected.
        self.assertIsNone(step_out_of_hold(hold, free, eager))

        more = normalize_tty(
            "Message --More--\n###@.\n.....\nDlvl:2 HP:10(10) Pw:4(4) AC:5 Exp:2\nT:12\n",
            cols=80,
            rows=5,
        )
        self.assertEqual(more.prompt, "more")
        self.assertIsNone(step_out_of_hold(hold, more, eager))
        self.assertIsNone(step_out_of_hold(hold, obs(("### .      ", "           ")), eager))
        acting = PolicyDecision(
            "midlevel", "assess_contact", "x", actions=(Action(type="text", text="h"),)
        )
        self.assertIsNone(step_out_of_hold(acting, free, eager))
        self.assertIsNone(
            step_out_of_hold(PolicyDecision("strategic", "food_emergency", "x"), free, eager)
        )

    def test_step_out_guard_accepts_only_one_cardinal_move(self):
        assert_step_out_safe([Action(type="text", text="h")])
        for bad in (
            [],
            [Action(type="text", text=".")],
            [Action(type="text", text="a")],
            [Action(type="text", text=">")],
            [Action(type="key", key="Enter")],
            [Action(type="text", text="h"), Action(type="text", text="j")],
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(RuntimeError):
                    assert_step_out_safe(bad)


if __name__ == "__main__":
    unittest.main()
