import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER = REPO_ROOT / "lib" / "overlay_machine_rows.py"

spec = importlib.util.spec_from_file_location("overlay_machine_rows", HELPER)
assert spec and spec.loader
omr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(omr)


def narrow_fit(lines, width=5):
    return [line if len(line) <= width else line[:width] + "…" for line in lines]


class OverlayMachineRowsTest(unittest.TestCase):
    def test_machine_rows_survive_width_fitting(self):
        module = SimpleNamespace(W=5, fit_dashboard_lines=narrow_fit)
        omr.install_machine_row_preservation(module)
        machine = '  HANJUKU_EGG_JSON: {"side":"ally","name":"ワラワラ"}'
        human = "  通常行: あいうえお"
        fitted = module.fit_dashboard_lines([machine, human])
        self.assertEqual(fitted, [machine, "  通常行…"])

    def test_install_is_idempotent(self):
        module = SimpleNamespace(W=5, fit_dashboard_lines=narrow_fit)
        omr.install_machine_row_preservation(module)
        first = module.fit_dashboard_lines
        omr.install_machine_row_preservation(module)
        self.assertIs(module.fit_dashboard_lines, first)

    def test_projection_rows_survive_width_fitting(self):
        module = SimpleNamespace(W=5, fit_dashboard_lines=narrow_fit)
        omr.install_machine_row_preservation(module)
        row = "  余白判断: {\"kind\":\"march\"}"
        self.assertEqual(module.fit_dashboard_lines([row]), [row])


if __name__ == "__main__":
    unittest.main()
