import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics_radio_archive", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RadioArchiveDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.collector = load_collector()

    @staticmethod
    def systemctl_answer(active, enabled):
        return (0, "\n".join((
            "LoadState=loaded",
            f"ActiveState={active}",
            f"UnitFileState={enabled}",
            "Result=success",
            "ExecMainCode=1",
            "ExecMainStatus=0",
        )))

    def collect(self, root, now):
        def fake_systemctl(scope, args, timeout=5):
            self.assertIn("radio-archive.timer", args)
            if scope == "system":
                return self.systemctl_answer("active", "enabled")
            return self.systemctl_answer("inactive", "not-found")

        with mock.patch.object(self.collector, "_systemctl_scope", side_effect=fake_systemctl):
            return self.collector._collect_radio_archive(root, now)

    @staticmethod
    def write_state(root, data):
        state_dir = root / "tmp" / "state"
        state_dir.mkdir(parents=True)
        (state_dir / "radio_archive_pushed.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

    def test_absent_state_and_timer_scope_projection(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.collect(Path(tmp), 100000)
        self.assertEqual(result["state"], {
            "record": "absent", "outcome": "unknown", "age_sec": -1, "file_count": -1,
        })
        self.assertEqual(result["timer"], {
            "system_active": "active", "system_enabled": "enabled",
            "user_active": "inactive", "user_enabled": "not-found",
        })

    def test_valid_push_state_projects_fixed_facts_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_state(root, {
                "version": 1,
                "updated_at": 99000,
                "last_push_at": 99000,
                "last_file_count": 7,
                "last_status": "ok",
                "private_note": "PRIVATE",
            })
            result = self.collect(root, 100000)
        self.assertEqual(result["state"], {
            "record": "present", "outcome": "ok", "age_sec": 1000, "file_count": 7,
        })
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_malformed_missing_and_future_records_are_fixed_statuses(self):
        cases = (
            ({"last_status": "ok"}, "invalid"),
            ({"last_push_at": 100500, "last_status": "ok"}, "future"),
        )
        for data, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.write_state(root, data)
                result = self.collect(root, 100000)
                self.assertEqual(result["state"]["record"], expected)

    def test_radio_archive_is_not_hard_kept_health_evidence(self):
        self.assertNotIn("radio_archive", self.collector._HARD_KEEP)

    def test_invalid_timer_states_stay_unknown(self):
        def fake_systemctl(scope, args, timeout=5):
            return self.systemctl_answer("unexpected", "also-unexpected")

        with mock.patch.object(self.collector, "_systemctl_scope", side_effect=fake_systemctl):
            projection = self.collector._radio_archive_timer_projection("system")
        self.assertEqual(projection, {"active": "unknown", "enabled": "unknown"})

    def test_non_regular_or_oversized_state_is_unsafe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "tmp" / "state"
            state_dir.mkdir(parents=True)
            (state_dir / "radio_archive_pushed.json").symlink_to("/dev/null")
            result = self.collect(root, 100000)
            self.assertEqual(result["state"]["record"], "unsafe")

            (state_dir / "radio_archive_pushed.json").unlink()
            (state_dir / "radio_archive_pushed.json").write_bytes(b" " * 65537)
            result = self.collect(root, 100000)
        self.assertEqual(result["state"]["record"], "unsafe")


if __name__ == "__main__":
    unittest.main()
