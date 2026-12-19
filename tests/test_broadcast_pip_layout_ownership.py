"""PiP スロットのブラウザレイアウト契約を pytest 経路へ載せるラッパー。

playwright は docich 本体の依存ではないため、mjs 側は playwright が解決
できる環境でのみブラウザ実測を行い、できない環境では skip する（静的な
1px 回帰契約は tests/test_broadcast_yield_pip.py が環境非依存で担保）。
"""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "tests" / "test_broadcast_pip_layout.mjs"


class BroadcastPipLayoutOwnershipTest(unittest.TestCase):
    def test_node_layout_contract(self):
        if shutil.which("node") is None:
            self.skipTest("Node.js unavailable")
        result = subprocess.run(
            ["node", "--test", str(TEST)], cwd=ROOT,
            capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
