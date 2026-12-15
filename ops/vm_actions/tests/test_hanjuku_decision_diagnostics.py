import ast
import importlib.util
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def _source_screen_kinds():
    """Re-derive the screen-kind vocabulary the runtime can actually emit."""
    kinds = set()
    # The policy and bot live in the layered docich.hanjuku package; the old
    # hanjuku_bot/hanjuku_policy modules are facades kept in the scan.
    for path in (ROOT / "src" / "docich" / "hanjuku_screen.py",
                 ROOT / "src" / "docich" / "hanjuku_bot.py",
                 ROOT / "src" / "docich" / "hanjuku_policy.py",
                 *sorted((ROOT / "src" / "docich" / "hanjuku").rglob("*.py"))):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "classify_text"):
                for inner in ast.walk(node):
                    if (isinstance(inner, ast.Return)
                            and isinstance(inner.value, ast.Constant)
                            and isinstance(inner.value.value, str)):
                        kinds.add(inner.value.value)
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not (isinstance(target, ast.Attribute) and target.attr == "kind"
                    and isinstance(target.value, ast.Name) and target.value.id == "screen"
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                continue
            kinds.add(node.value.value)
    return kinds


class HanjukuDecisionDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="hanjuku-decision-diagnostics-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        spec = importlib.util.spec_from_file_location("decision_diagnostics", COLLECTOR)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.identity = dict(game="hanjuku-hero", runtime_id="g574-0123abcd",
                             generation=574, lease_id="PRIVATE_LEASE")
        self.runtime = self.root / "runtimes" / self.identity["runtime_id"]
        self.runtime.mkdir(parents=True)
        self.canonical = self.root / "game_switch.json"
        self.canonical.write_text(json.dumps(dict(phase="ready", active=self.identity)))
        self.run = self.runtime / "hanjuku_run.json"
        self.run.write_text(json.dumps({**self.identity, "playing": True}))
        self.log = self.runtime / "hanjuku_decisions.jsonl"

    def plan(self, screen_kind="month_menu", buttons=("a",), at=99.0, **overrides):
        fields = dict(
            schema=1, **self.identity, at=at, event="action_plan",
            screen_kind=screen_kind,
            planned_actions=[{"type": "pad", "buttons": list(buttons), "hold_ms": 100}],
            chart_step="PRIVATE_CHART_STEP", reason_decisions=["PRIVATE_DECISION"],
            decision_id="PRIVATE_DECISION_ID", frame_sha256="PRIVATE_FRAME",
            strategy_variant="chart_adjusted",
            observed_metric={"general": "PRIVATE_GENERAL"},
        )
        fields.update(overrides)
        return fields

    def decision(self, **overrides):
        fields = dict(schema=1, **self.identity, at=99.0, event="decision",
                      decision="PRIVATE_DECISION", reason="PRIVATE_REASON",
                      chart_step="PRIVATE_CHART_STEP")
        fields.update(overrides)
        return fields

    def write(self, rows):
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows),
                            encoding="utf-8")
        return self.log

    def collect(self, now=100):
        return self.module._collect_hanjuku_decision_plans(self.root, now)

    def test_repeated_operation_is_projected_without_private_tokens(self):
        self.write([self.plan("month_menu", ("b",), at=90),
                    self.plan("text", ("b",), at=95),
                    self.plan("text", ("b",), at=96),
                    self.plan("text", ("b",), at=97),
                    self.decision(at=98),
                    self.plan("text", ("b",), at=99)])
        before = {path.name: path.read_bytes() for path in self.runtime.iterdir()}

        output = self.collect()

        self.assertEqual(output["status"], "available")
        self.assertEqual(output["matched_records"], 6)
        self.assertEqual(output["rejected_records"], 0)
        self.assertEqual(output["plan_records"], 5)
        self.assertEqual(output["window_plans"], 5)
        self.assertEqual(output["distinct_signatures"], 2)
        self.assertEqual(output["distinct_screen_kinds"], 2)
        self.assertEqual(output["screen_kind_counts"], {"text": 4, "month_menu": 1})
        self.assertEqual(output["button_counts"]["b"], 5)
        self.assertEqual(output["button_counts"]["a"], 0)
        self.assertEqual(output["top_signature"],
                         {"screen_kind": "text", "buttons": ["b"], "count": 4})
        self.assertEqual(output["trailing_repeat"],
                         {"period": 1, "repeats": 4,
                          "signatures": [{"screen_kind": "text", "buttons": ["b"]}]})
        self.assertEqual(output["last_plan_age_sec"], 1)
        self.assertNotIn("PRIVATE", json.dumps(output))
        self.assertNotIn(self.identity["runtime_id"], json.dumps(output))
        self.assertEqual(before, {path.name: path.read_bytes()
                                  for path in self.runtime.iterdir()})

    def test_alternating_actions_are_reported_as_a_two_step_cycle(self):
        self.write([self.plan("text", ("b",) if index % 2 else ("a",), at=99)
                    for index in range(8)])
        output = self.collect()
        self.assertEqual(output["distinct_signatures"], 2)
        self.assertEqual(output["top_signature"],
                         {"screen_kind": "text", "buttons": ["a"], "count": 4})
        self.assertEqual(output["trailing_repeat"],
                         {"period": 2, "repeats": 4,
                          "signatures": [{"screen_kind": "text", "buttons": ["a"]},
                                         {"screen_kind": "text", "buttons": ["b"]}]})

    def test_tied_valid_and_invalid_buttons_keep_the_projection(self):
        invalid = self.plan("text", planned_actions="PRIVATE_ACTIONS")
        valid = self.plan("text", ("a",))
        for unit in ([invalid, valid], [valid, invalid]):
            with self.subTest(first_actions=unit[0]["planned_actions"]):
                self.write(unit * 2)
                output = self.collect()
                self.assertEqual(output["status"], "available")
                self.assertEqual(output["matched_records"], 4)
                self.assertEqual(output["rejected_records"], 0)
                self.assertEqual(output["window_plans"], 4)
                self.assertEqual(output["distinct_signatures"], 2)
                self.assertEqual(output["screen_kind_counts"], {"text": 4})
                self.assertEqual(output["button_counts"]["a"], 2)
                self.assertEqual(output["top_signature"],
                                 {"screen_kind": "text", "buttons": ["a"], "count": 2})
                self.assertEqual(output["trailing_repeat"]["period"], 2)
                self.assertEqual(output["trailing_repeat"]["repeats"], 2)
                self.assertNotIn("PRIVATE", json.dumps(output))

    def test_empty_buttons_remain_distinct_from_invalid_buttons(self):
        invalid = self.plan("text", planned_actions="PRIVATE_ACTIONS")
        empty = self.plan("text", (), planned_actions=[])
        for unit in ([invalid, empty], [empty, invalid]):
            with self.subTest(first_actions=unit[0]["planned_actions"]):
                self.write(unit * 2)
                output = self.collect()
                self.assertEqual(output["status"], "available")
                self.assertEqual(output["distinct_signatures"], 2)
                self.assertEqual(output["top_signature"],
                                 {"screen_kind": "text", "buttons": [], "count": 2})
                self.assertTrue(all(count == 0 for count in output["button_counts"].values()))
                self.assertEqual(output["trailing_repeat"],
                                 {"period": 2, "repeats": 2,
                                  "signatures": [{"screen_kind": "text", "buttons": None},
                                                 {"screen_kind": "text", "buttons": []}]
                                  if unit[0] is invalid else
                                  [{"screen_kind": "text", "buttons": []},
                                   {"screen_kind": "text", "buttons": None}]})

    def test_signature_ties_are_deterministic_in_any_record_order(self):
        cases = [
            ([self.plan("text", ("b",)), self.plan("text", ("a",))],
             {"screen_kind": "text", "buttons": ["a"], "count": 1}),
            ([self.plan("text", ("a",)), self.plan("text", (), planned_actions=[])],
             {"screen_kind": "text", "buttons": [], "count": 1}),
            ([self.plan("text", ("a",)), self.plan("month_menu", ("b",))],
             {"screen_kind": "month_menu", "buttons": ["b"], "count": 1}),
            ([self.plan("month_menu", ("a",)), self.plan("text", ("b",)),
              self.plan("text", ("b",))],
             {"screen_kind": "text", "buttons": ["b"], "count": 2}),
        ]
        for rows, expected in cases:
            for offset in range(len(rows)):
                ordered = rows[offset:] + rows[:offset]
                with self.subTest(expected=expected, first_kind=ordered[0]["screen_kind"]):
                    self.write(ordered)
                    output = self.collect()
                    self.assertEqual(output["status"], "available")
                    self.assertEqual(output["top_signature"], expected)

    def test_a_plan_that_sends_nothing_is_not_reported_as_an_operation(self):
        self.write([self.plan("unknown", (), at=99, planned_actions=[])] * 3
                   + [self.plan("text", ("a",), at=99)])
        output = self.collect()
        self.assertEqual(output["top_signature"],
                         {"screen_kind": "unknown", "buttons": [], "count": 3})
        self.assertEqual(output["trailing_repeat"],
                         {"period": None, "repeats": 1,
                          "signatures": [{"screen_kind": "text", "buttons": ["a"]}]})
        self.assertEqual(output["button_counts"]["a"], 1)

    def test_unlisted_kind_button_and_shape_fail_closed(self):
        self.write([
            self.plan("PRIVATE_KIND", ("PRIVATE_BUTTON",), at=90),
            self.plan("month_menu", (), at=91, planned_actions="PRIVATE_ACTIONS"),
            self.plan("month_menu", ("a",), at=92,
                      planned_actions=[{"type": "PRIVATE_TYPE", "buttons": ["a"]}]),
            self.plan("month_menu", ("a",), at=93,
                      planned_actions=[{"type": "pad", "buttons": ["a"] * 9}]),
            self.plan("month_menu", ("a",), at=94,
                      planned_actions=[{"type": "pad", "buttons": ["a"]}] * 5),
            self.plan(True, ("a",), at=95),
        ])
        output = self.collect()
        self.assertEqual(output["status"], "available")
        self.assertEqual(output["screen_kind_counts"],
                         {"other": 2, "month_menu": 4})
        self.assertEqual(output["top_signature"],
                         {"screen_kind": "month_menu", "buttons": None, "count": 4})
        self.assertEqual(output["trailing_repeat"],
                         {"period": None, "repeats": 1,
                          "signatures": [{"screen_kind": "other", "buttons": ["a"]}]})
        self.assertEqual(output["button_counts"]["other"], 1)
        self.assertNotIn("PRIVATE", json.dumps(output))

    def test_foreign_and_malformed_rows_never_count_as_current_plans(self):
        self.write([
            self.plan(lease_id="PRIVATE_OTHER_LEASE", at=99),
            self.plan(generation=True, at=99),
            self.plan(event="PRIVATE_EVENT", at=99),
            self.plan(schema=True, at=99),
            self.plan(at=float("nan")),
            self.plan(at=101),
            self.plan("month_menu", ("b",), at=99),
        ])
        with self.log.open("a") as stream:
            stream.write("not json\n")
        output = self.collect()
        self.assertEqual(output["status"], "partial")
        self.assertEqual(output["matched_records"], 1)
        self.assertEqual(output["rejected_records"], 7)
        self.assertEqual(output["plan_records"], 1)
        self.assertEqual(output["trailing_repeat"],
                         {"period": None, "repeats": 1,
                          "signatures": [{"screen_kind": "month_menu", "buttons": ["b"]}]})
        self.assertNotIn("PRIVATE", json.dumps(output))

    def test_only_malformed_rows_do_not_report_zero_repeats(self):
        self.write([self.plan(lease_id="PRIVATE_OTHER_LEASE")])
        output = self.collect()
        self.assertEqual(output["status"], "unavailable")
        self.assertIsNone(output["window_plans"])
        self.assertIsNone(output["trailing_repeat"])
        self.assertIsNone(output["screen_kind_counts"])

    def test_missing_and_empty_sources_report_unknown_not_health(self):
        output = self.collect()
        self.assertEqual(output["status"], "unavailable")
        self.assertIsNone(output["sampled_bytes"])
        self.assertIsNone(output["plan_records"])
        self.write([])
        output = self.collect()
        self.assertEqual(output["status"], "unavailable")
        self.assertEqual(output["sampled_lines"], 0)
        self.assertIsNone(output["trailing_repeat"])

    def test_bounded_tail_and_window_are_not_full_history(self):
        self.write([])
        self.log.write_text("padding\n" * 20000 + json.dumps(self.plan("text", ("b",))) + "\n")
        output = self.collect()
        self.assertIs(output["tail_truncated"], True)
        self.assertLessEqual(output["sampled_bytes"], self.module.HANJUKU_DECISION_LOG_MAX_BYTES)
        self.assertLessEqual(output["sampled_lines"], self.module.HANJUKU_DECISION_LOG_MAX_LINES)
        self.assertEqual(output["plan_records"], 1)
        self.log.write_text("x" * (self.module.HANJUKU_DECISION_LOG_MAX_BYTES + 10))
        output = self.collect()
        self.assertIs(output["tail_truncated"], True)
        self.assertIsNone(output["plan_records"])
        self.write([self.plan("text", ("a",), at=99)] * 200)
        output = self.collect()
        self.assertEqual(output["plan_records"], 200)
        self.assertEqual(output["window_plans"], self.module.HANJUKU_DECISION_WINDOW_PLANS)
        self.assertEqual(output["trailing_repeat"],
                         {"period": 1, "repeats": 128,
                          "signatures": [{"screen_kind": "text", "buttons": ["a"]}]})

    def test_line_limit_omits_older_plans_even_when_byte_limit_allows_them(self):
        self.write([self.plan("battle", ("y",), at=99)] + [self.plan("month_menu", ("a",), at=99)] * 1099)
        with mock.patch.object(self.module, "HANJUKU_DECISION_LOG_MAX_BYTES", 4 * 1024 * 1024):
            output = self.collect()
        self.assertIs(output["tail_truncated"], True)
        self.assertEqual(output["sampled_lines"], 1024)
        self.assertEqual(output["plan_records"], 1024)
        self.assertEqual(output["screen_kind_counts"], {"month_menu": 128})
        self.assertEqual(output["button_counts"]["y"], 0)

    def test_gate_requires_the_active_playing_hanjuku_runtime(self):
        self.write([self.plan()])
        for change in ({"playing": False}, {"terminal_reason": "game_over"},
                       {"terminal_candidate": "game_over"}, {"generation": 573}):
            with self.subTest(change=change):
                self.run.write_text(json.dumps({**self.identity, "playing": True, **change}))
                self.assertEqual(self.collect()["status"], "unavailable")
        self.run.write_text(json.dumps({**self.identity, "playing": True}))
        self.canonical.write_text(json.dumps(dict(phase="draining", active=self.identity)))
        self.assertEqual(self.collect()["status"], "unavailable")
        self.canonical.write_text(json.dumps(dict(
            phase="ready", active={**self.identity, "runtime_id": "../PRIVATE_PATH"})))
        self.assertEqual(self.collect()["status"], "unavailable")

    def test_bad_clock_and_generation_change_during_read_discard_the_projection(self):
        self.write([self.plan()])
        for now in (float("nan"), float("inf"), -1, True):
            with self.subTest(now=now):
                self.assertEqual(self.collect(now)["status"], "unavailable")
        original = self.module._read_hanjuku_scene_record
        calls = 0

        def read(path):
            nonlocal calls
            data = original(path)
            if path.name == "game_switch.json":
                calls += 1
                if calls == 2:
                    data["active"]["generation"] = 575
            return data

        with mock.patch.object(self.module, "_read_hanjuku_scene_record", side_effect=read):
            output = self.collect()
        self.assertEqual(output["status"], "identity_changed")
        self.assertIsNone(output["trailing_repeat"])
        self.assertIsNone(output["plan_records"])

    def test_symlink_fifo_and_unsafe_runtime_directory_are_rejected(self):
        self.write([self.plan()])
        data = self.log.read_bytes()
        self.log.unlink()
        os.mkfifo(self.log)
        self.assertEqual(self.collect()["status"], "unavailable")
        self.log.unlink()
        self.log.symlink_to(self.run)
        self.assertEqual(self.collect()["status"], "unavailable")
        self.log.unlink()
        self.log.write_bytes(data)
        moved = self.runtime.with_name("private-moved-runtime")
        self.runtime.rename(moved)
        self.runtime.symlink_to(moved, target_is_directory=True)
        self.assertEqual(self.collect()["status"], "unavailable")

    def test_programs_project_decision_plans_only_for_the_active_hanjuku_corner(self):
        self.write([self.plan("text", ("b",))])

        def collect_corner(_state_dir, payload, _now):
            payload["game_switch"] = {"active_game": "hanjuku-hero"}
            payload["retro_corner"] = {"readable": True, "status": "active",
                                       "game": "hanjuku-hero"}

        with ExitStack() as stack:
            for name, result in {
                "_rotation_timer_selection": ("docich-corner-rotation.timer", False),
                "_unit_is_active": True, "_unit_is_enabled": True,
                "_collect_boundary": {}, "_collect_ab": {}, "_collect_soren_game": {},
                "_collect_hanjuku_predictions": {}, "_collect_hanjuku_narration_playback": {},
                "_collect_hanjuku_scene_narration": {},
            }.items():
                stack.enter_context(mock.patch.object(self.module, name, return_value=result))
            stack.enter_context(mock.patch.object(self.module, "_collect_corner_files",
                                                   side_effect=collect_corner))
            output = self.module._collect_programs(self.root, self.root, 100)
        self.assertEqual(output["retro_corner"]["decision_plans"]["status"], "available")

        def collect_other(_state_dir, payload, _now):
            payload["game_switch"] = {"active_game": "gnurobots"}
            payload["retro_corner"] = {"readable": True, "status": "active",
                                       "game": "gnurobots"}

        with ExitStack() as stack:
            for name, result in {
                "_rotation_timer_selection": ("docich-corner-rotation.timer", False),
                "_unit_is_active": True, "_unit_is_enabled": True,
                "_collect_boundary": {}, "_collect_ab": {}, "_collect_soren_game": {},
                "_collect_hanjuku_predictions": {}, "_collect_hanjuku_narration_playback": {},
                "_collect_hanjuku_scene_narration": {},
            }.items():
                stack.enter_context(mock.patch.object(self.module, name, return_value=result))
            stack.enter_context(mock.patch.object(self.module, "_collect_corner_files",
                                                   side_effect=collect_other))
            output = self.module._collect_programs(self.root, self.root, 100)
        self.assertNotIn("decision_plans", output["retro_corner"])

    def test_repeat_detail_survives_the_soft_budget_but_not_the_hard_ceiling(self):
        def payload(projection):
            return {
                "corners": {"retro_corner": {"decision_plans": projection}},
                "hanjuku_tactical": {"status": "ok", "chapter": 1},
                "nethack_history": {"daily": {"records": []},
                                    "completed_runs": {"records": []}},
                "ai": {"recent_events": [], "anomalous_components": {}},
                "workers": {"details": {}},
                "soren91_drop_profile": {"profileStatus": "missing"},
                "pulse_sink_inputs": {"streams": []},
            }

        projection = {"status": "available", "window_plans": 128,
                      "trailing_repeat": {"period": 1, "repeats": 128,
                                          "signatures": [{"screen_kind": "month_menu",
                                                          "buttons": ["b"]}]}}
        size = len(self.module._diagnostics_budget(payload(projection)).encode())
        # A full soft budget drops other optional detail, not this projection.
        with mock.patch.object(self.module, "MAX_JSON_BYTES", size - 64):
            kept = payload(projection)
            self.module._diagnostics_budget(kept)
        self.assertEqual(kept["corners"]["retro_corner"]["decision_plans"], projection)
        self.assertEqual(kept["hanjuku_tactical"]["status"], "output_omitted")
        # Approaching the gateway's hard ceiling would fail the whole operation,
        # so this field is dropped instead.
        with mock.patch.object(self.module, "HARD_JSON_BYTES", size - 64):
            dropped = payload(projection)
            self.module._diagnostics_budget(dropped)
        self.assertEqual(dropped["corners"]["retro_corner"]["decision_plans"],
                         {"status": "output_omitted"})

    def egg_counts(self, now=100):
        return self.module._hanjuku_egg_outcome_counts(
            self.runtime, self.identity, now)

    def test_egg_outcome_counts_by_version_with_noise_excluded(self):
        v1974 = "hanjuku-chart-v1974-dying-egg-rescue"
        v1973 = "hanjuku-chart-v1973-older"
        rows = [
            self.decision(decision="battle_egg_before_retreat", at=90,
                          bot_version=v1974, general="どうし",
                          observed_metric={"dying_with_egg": True}),
            self.decision(decision="battle_egg_before_retreat", at=91,
                          bot_version=v1974,
                          observed_metric={"dying_with_egg": 1}),
            self.decision(decision="battle_hero_survival_recheck", at=92,
                          bot_version=v1974),
            self.decision(decision="battle_result", at=93, bot_version=v1974,
                          ally="どうし", outcome="win", castle="PRIVATE_CASTLE",
                          observed_metric={"egg_available_unused": True}),
            self.decision(decision="battle_result", at=94, bot_version=v1974,
                          ally="しゅじんこう", outcome="loss",
                          observed_metric={"egg_available_unused": True,
                                           "egg_white_seen": True,
                                           "egg_selected": 0}),
            self.decision(decision="battle_result", at=95, bot_version=v1974,
                          ally="PRIVATE_GENERAL", outcome="loss",
                          observed_metric={"egg_available_unused": False,
                                           "egg_white_seen": True,
                                           "egg_selected": 1}),
            self.decision(decision="battle_result", at=96, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_white_seen": True,
                                           "egg_selected": True}),
            self.decision(decision="battle_result", at=97, bot_version=v1974,
                          ally="PRIVATE_GENERAL", outcome="loss",
                          observed_metric={"egg_white_seen": True}),
            self.decision(decision="battle_result", at=98, bot_version=v1974,
                          ally="PRIVATE_GENERAL", outcome="loss",
                          observed_metric={"egg_available_unused": True,
                                           "egg_white_seen": False,
                                           "egg_selected": 0}),
            self.decision(decision="battle_result", at=99, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric="PRIVATE_METRIC"),
            self.decision(decision="battle_egg_before_retreat", at=90,
                          bot_version=v1973,
                          observed_metric={"dying_with_egg": True}),
            self.decision(decision="battle_result", at=91, bot_version=v1973,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True,
                                           "egg_white_seen": True,
                                           "egg_selected": 0}),
            self.decision(decision="order_start", at=92, bot_version=v1973),
            # Noise: wrong event, foreign identity, invalid at.
            self.decision(event="action_plan", decision="battle_result", at=99,
                          bot_version=v1974, ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
            self.decision(decision="battle_egg_before_retreat", at=99,
                          lease_id="PRIVATE_OTHER_LEASE", bot_version=v1974,
                          observed_metric={"dying_with_egg": True}),
            self.decision(decision="battle_egg_before_retreat", at="bad",
                          bot_version=v1974,
                          observed_metric={"dying_with_egg": True}),
            self.decision(decision="battle_result", at=True, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
            # Out-of-range at (negative / future vs now=100) is excluded, so
            # window_sec stays bounded like _hanjuku_decision_rows.
            self.decision(decision="battle_result", at=-1, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
            self.decision(decision="battle_result", at=10 ** 6, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
        ]
        self.write(rows)
        with self.log.open("a") as stream:
            stream.write("not json\n[]\n")

        output = self.egg_counts()

        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["window_rows"], 13)
        self.assertEqual(output["window_sec"], 10)
        self.assertEqual(output["versions_omitted"], 0)
        self.assertEqual(output["versions"][v1974], {
            "rows": 10, "egg_rescue": 2, "egg_rescue_dying": 1,
            "hero_recheck": 1, "battle_results": 7, "battle_losses": 6,
            "loss_egg_available_unused": 2, "loss_egg_white_seen": 1,
            "hero_egg_rescue": 1, "hero_egg_rescue_dying": 1,
            "hero_results": 4, "hero_losses": 3,
            "hero_loss_egg_available_unused": 1})
        self.assertEqual(output["versions"][v1973], {
            "rows": 3, "egg_rescue": 1, "egg_rescue_dying": 1,
            "hero_recheck": 0, "battle_results": 1, "battle_losses": 1,
            "loss_egg_available_unused": 1, "loss_egg_white_seen": 1,
            "hero_egg_rescue": 0, "hero_egg_rescue_dying": 0,
            "hero_results": 1, "hero_losses": 1,
            "hero_loss_egg_available_unused": 1})
        encoded = json.dumps(output, ensure_ascii=False)
        for name in ("PRIVATE_GENERAL", "PRIVATE_CASTLE", "PRIVATE_METRIC",
                     "どうし", "しゅじんこう"):
            self.assertNotIn(name, encoded)

    def test_battle_observability_reuses_the_decision_tail_without_private_values(self):
        rows = [
            self.decision(decision="battle_occlusion_readthrough", at=90,
                          match_source="attack_plan",
                          adopted_name="PRIVATE_NAME", fragment="PRIVATE_FRAGMENT",
                          observed_metric={
                              "match_source": "attack_plan",
                              "evidence": "voiced_mark_fade",
                              "adopted_name": "PRIVATE_NAME"}),
            self.decision(decision="attack_successor_capture_evidence", at=91,
                          castle="PRIVATE_CASTLE",
                          observed_metric={"capture_source": "world_map"}),
            self.decision(decision="battle_transition_frame", at=92,
                          screen="unknown", phase="transition",
                          observed_metric={
                              "dark25": 0.91,
                              "battle_panel_present": False,
                              "hand_present": False,
                              "text_chars": 0,
                              "pending": [
                                  "successor_seen",
                                  "command_open_pending",
                                  "card_flow:PRIVATE_STAGE"]}),
            self.decision(decision="battle_transition_frame", at=93,
                          screen="text", phase="transition",
                          observed_metric={
                              "dark25": 0.1,
                              "battle_panel_present": True,
                              "hand_present": True,
                              "text_chars": 4,
                              "pending": []}),
            self.decision(decision="sortie_outcome", at=94,
                          general="PRIVATE_GENERAL",
                          observed_metric={
                              "cards_returned": ["PRIVATE_CARD"],
                              "card_stock_uncredited": {"PRIVATE_CARD": 1},
                              "card_return_audit": {
                                  "missing_cards": ["PRIVATE_CARD"]}}),
            self.decision(decision="sortie_outcome", at=95,
                          observed_metric={
                              "cards_returned": ["PRIVATE_CARD"],
                              "card_stock_uncredited": {},
                              "card_return_audit": {
                                  "receipt_confirm_tick": 900,
                                  "missing_cards": []}}),
        ]
        self.write(rows)

        output = self.module._hanjuku_egg_outcome_counts(
            self.runtime, self.identity, 100, include_battle_observability=True)
        battle = output["battle_observability"]

        self.assertEqual(battle["status"], "ok")
        self.assertEqual(battle["window_rows"], 6)
        self.assertEqual(battle["occlusion_readthrough"], 1)
        self.assertEqual(battle["occlusion_context_match"], 1)
        self.assertEqual(battle["occlusion_voiced_mark_fade"], 1)
        self.assertEqual(battle["capture_evidence"], 1)
        self.assertEqual(battle["capture_sources"],
                         {"roof": 0, "world_map": 1, "other": 0})
        self.assertEqual(battle["transition_frames"], 2)
        self.assertEqual(battle["transition_unknown_screen"], 1)
        self.assertEqual(battle["transition_dark80"], 1)
        self.assertEqual(battle["transition_panel_missing"], 1)
        self.assertEqual(battle["transition_hand_missing"], 1)
        self.assertEqual(battle["transition_text_present"], 1)
        self.assertEqual(battle["transition_pending_successor"], 1)
        self.assertEqual(battle["transition_pending_command_open"], 1)
        self.assertEqual(battle["transition_pending_card_flow"], 1)
        self.assertEqual(battle["card_return_rows"], 2)
        self.assertEqual(battle["card_return_uncredited"], 1)
        self.assertEqual(battle["card_return_missing"], 1)
        self.assertEqual(battle["card_return_receipt_missing"], 1)
        self.assertEqual(battle["last_age_sec"], {
            "occlusion_readthrough": 10,
            "capture_evidence": 9,
            "transition_frame": 7,
            "card_return": 5,
        })
        encoded = json.dumps(output, ensure_ascii=False)
        for private in ("PRIVATE_NAME", "PRIVATE_FRAGMENT", "PRIVATE_CASTLE",
                        "PRIVATE_GENERAL", "PRIVATE_CARD", "PRIVATE_STAGE"):
            self.assertNotIn(private, encoded)

    def test_egg_outcome_counts_read_previous_and_current_tails(self):
        v1974 = "hanjuku-chart-v1974-dying-egg-rescue"
        previous = self.runtime / "hanjuku_decisions.previous.jsonl"
        previous.write_text(json.dumps(self.decision(
            decision="battle_egg_before_retreat", at=80, bot_version=v1974,
            observed_metric={"dying_with_egg": True})) + "\n", encoding="utf-8")
        self.write([self.decision(
            decision="battle_result", at=95, bot_version=v1974,
            ally="PRIVATE_GENERAL", outcome="loss",
            observed_metric={"egg_available_unused": True})])

        output = self.egg_counts()

        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["window_rows"], 2)
        self.assertEqual(output["window_sec"], 20)
        counters = output["versions"][v1974]
        self.assertEqual(counters["egg_rescue_dying"], 1)
        self.assertEqual(counters["loss_egg_available_unused"], 1)

    def test_egg_outcome_counts_absent_files_and_empty_current(self):
        output = self.egg_counts()
        self.assertEqual(output, {"status": "unavailable", "window_rows": 0,
                                  "window_sec": 0, "versions_omitted": 0,
                                  "versions": {}})
        self.write([])
        output = self.egg_counts()
        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["window_rows"], 0)
        self.assertEqual(output["window_sec"], 0)
        self.assertEqual(output["versions"], {})

    def test_egg_outcome_counts_previous_only_is_ok(self):
        previous = self.runtime / "hanjuku_decisions.previous.jsonl"
        previous.write_text(json.dumps(self.decision(
            decision="battle_egg_before_retreat", at=80,
            bot_version="hanjuku-chart-v1974-dying-egg-rescue",
            observed_metric={"dying_with_egg": True})) + "\n", encoding="utf-8")

        output = self.egg_counts()

        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["window_rows"], 1)
        self.assertEqual(
            output["versions"]["hanjuku-chart-v1974-dying-egg-rescue"]
            ["egg_rescue_dying"], 1)

    def test_egg_outcome_counts_discards_partial_first_tail_line(self):
        tail = self.module.HANJUKU_EGG_OUTCOME_TAIL_BYTES
        junk = "x" * (tail + 16)
        row = self.decision(
            decision="battle_egg_before_retreat", at=99,
            bot_version="hanjuku-chart-v1974-dying-egg-rescue",
            observed_metric={"dying_with_egg": True})
        self.log.write_text(junk + "\n" + json.dumps(row) + "\n",
                            encoding="utf-8")

        output = self.egg_counts()

        self.assertEqual(output["status"], "ok")
        self.assertEqual(output["window_rows"], 1)
        self.assertEqual(
            output["versions"]["hanjuku-chart-v1974-dying-egg-rescue"]
            ["egg_rescue_dying"], 1)

    def test_egg_outcomes_included_in_chapter_one_ok_tactical(self):
        v1974 = "hanjuku-chart-v1974-dying-egg-rescue"
        bot = self.runtime / "hanjuku_bot.json"
        bot.write_text(json.dumps({
            "decision_trace": self.identity,
            "policy": {"chapter": 1, "tick": 100, "month": "1-1",
                       "captured": [], "garrison": {}, "sorties": {},
                       "general_location_unknown": []}}))
        os.utime(bot, (1000, 1000))
        self.write([
            self.decision(decision="battle_result", at=995, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
        ])

        output = self.module._collect_hanjuku_tactical(self.root, 1010)

        self.assertEqual(output["status"], "ok")
        egg = output["egg_outcomes"]
        self.assertEqual(egg["status"], "ok")
        self.assertEqual(egg["versions"][v1974]
                         ["hero_loss_egg_available_unused"], 1)
        self.assertEqual(output["battle_observability"]["status"], "ok")

    def test_egg_outcome_counts_cap_versions_at_eight(self):
        rows = [self.decision(decision="order_start", at=99)]
        for number in range(100, 109):
            version = f"hanjuku-chart-v{number}-a"
            rows.append(self.decision(decision="order_start", at=99,
                                      bot_version=version))
        rows.append(self.decision(decision="order_start", at=99,
                                  bot_version="hanjuku-chart-v100-a"))
        self.write(rows)

        output = self.egg_counts()

        self.assertEqual(output["window_rows"], 11)
        self.assertEqual(len(output["versions"]), 8)
        self.assertEqual(output["versions_omitted"], 2)
        self.assertEqual(output["versions"]["hanjuku-chart-v100-a"]["rows"], 2)
        self.assertIn("unknown", output["versions"])
        self.assertNotIn("hanjuku-chart-v101-a", output["versions"])

    def test_egg_outcomes_included_in_unsupported_chapter_tactical(self):
        v1974 = "hanjuku-chart-v1974-dying-egg-rescue"
        bot = self.runtime / "hanjuku_bot.json"
        bot.write_text(json.dumps({
            "decision_trace": self.identity,
            "policy": {"chapter": 2, "tick": 100, "month": "3-3"}}))
        os.utime(bot, (1000, 1000))
        self.write([
            self.decision(decision="battle_egg_before_retreat", at=990,
                          bot_version=v1974,
                          observed_metric={"dying_with_egg": True}),
            self.decision(decision="battle_result", at=995, bot_version=v1974,
                          ally="どうし", outcome="loss",
                          observed_metric={"egg_available_unused": True}),
        ])

        output = self.module._collect_hanjuku_tactical(self.root, 1010)

        self.assertEqual(output["status"], "unsupported_chapter")
        egg = output["egg_outcomes"]
        self.assertEqual(egg["status"], "ok")
        self.assertEqual(egg["versions"][v1974]["egg_rescue_dying"], 1)
        self.assertEqual(egg["versions"][v1974]["hero_loss_egg_available_unused"], 1)
        self.assertNotIn("どうし", json.dumps(egg, ensure_ascii=False))

    def test_egg_outcomes_survive_headroom_and_omission_stubs(self):
        egg = {"status": "ok", "window_rows": 1, "window_sec": 0,
               "versions_omitted": 0,
               "versions": {"hanjuku-chart-v1974-x": {"rows": 1}}}
        section = {"status": "ok", "egg_outcomes": egg,
                   "policy": {"recent_decisions": [{"x": index} for index in range(8)]}}
        compacted = self.module._compact_hanjuku_headroom(section)
        self.assertEqual(compacted["egg_outcomes"], egg)
        stub = self.module._section_omission_stub(
            "hanjuku_tactical", {"egg_outcomes": egg, "policy": {"chapter": 1}})
        self.assertEqual(stub["egg_outcomes"], egg)
        payload = {
            "corners": {"retro_corner": {"status": "active"}},
            "hanjuku_tactical": {"status": "ok", "chapter": 1,
                                 "egg_outcomes": egg, "policy": {"chapter": 1}},
            "nethack_history": {"daily": {"records": []},
                                "completed_runs": {"records": []}},
            "ai": {"recent_events": [], "anomalous_components": {}},
            "workers": {"details": {}},
            "soren91_drop_profile": {"profileStatus": "missing"},
            "pulse_sink_inputs": {"streams": []},
            "filler": "x" * 60000,
        }
        soft = json.loads(self.module._diagnostics_budget(payload))
        self.assertEqual(soft["hanjuku_tactical"]["status"], "output_omitted")
        self.assertEqual(soft["hanjuku_tactical"]["egg_outcomes"], egg)

    def test_screen_kind_allowlist_covers_the_runtime_vocabulary(self):
        kinds = _source_screen_kinds()
        self.assertGreaterEqual(len(kinds), 30)
        self.assertTrue(kinds <= self.module.HANJUKU_DECISION_SCREEN_KINDS,
                        msg=f"unlisted screen kinds: {sorted(kinds - self.module.HANJUKU_DECISION_SCREEN_KINDS)}")


if __name__ == "__main__":
    unittest.main()
