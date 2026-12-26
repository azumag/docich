import importlib.util
from pathlib import Path
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "lib" / "overlay_text.py"

spec = importlib.util.spec_from_file_location("overlay_text", HELPER)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class OverlayTextTests(unittest.TestCase):
    def test_surrogate_and_nul_from_runtime_logs_are_replaced(self) -> None:
        normalized = module.normalize_overlay_text("before\udcffmiddle\x00after")
        normalized.encode("utf-8")
        self.assertNotIn("\udcff", normalized)
        self.assertNotIn("\x00", normalized)
        self.assertIn("before", normalized)
        self.assertIn("after", normalized)

    def test_none_and_empty_values_become_empty_text(self) -> None:
        self.assertEqual(module.normalize_overlay_text(None), "")
        self.assertEqual(module.normalize_overlay_text(""), "")


if __name__ == "__main__":
    unittest.main()
