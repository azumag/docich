from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class FetchMarketWrapperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.canonical = base / "canonical"
        self.runtime = base / "runtime"
        (self.canonical / "lib").mkdir(parents=True)
        (self.runtime / "lib").mkdir(parents=True)
        shutil.copy2(ROOT / "fetch_market.sh", self.canonical / "fetch_market.sh")
        helper = self.canonical / "lib" / "fetch_market.py"
        helper.write_text(
            "import os, sys\n"
            "print('cwd=' + os.getcwd())\n"
            "print('soren_root=' + os.environ.get('SOREN_ROOT', ''))\n"
            "print('args=' + '\\x1f'.join(sys.argv[1:]))\n"
            "raise SystemExit(int(os.environ.get('FETCH_MARKET_TEST_RC', '0')))\n",
            encoding="utf-8",
        )

    def run_wrapper(self, *args, env=None):
        merged = os.environ.copy()
        merged["SOREN_ROOT"] = str(self.runtime)
        if env:
            merged.update(env)
        return subprocess.run(
            ["bash", str(self.canonical / "fetch_market.sh"), *args],
            cwd=self.runtime,
            env=merged,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

    def test_delegates_to_canonical_helper_from_runtime_cwd(self):
        poison = self.runtime / "lib" / "fetch_market.py"
        poison.write_text("raise SystemExit('runtime helper must not run')\n", encoding="utf-8")
        result = self.run_wrapper("--limit", "3")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cwd=" + os.path.realpath(self.runtime), result.stdout)
        self.assertIn("soren_root=" + os.path.realpath(self.runtime), result.stdout)
        self.assertIn("args=--limit\x1f3", result.stdout)

    def test_helper_exit_status_is_preserved(self):
        result = self.run_wrapper(env={"FETCH_MARKET_TEST_RC": "23"})

        self.assertEqual(result.returncode, 23)

    def test_missing_helper_fails_closed(self):
        (self.canonical / "lib" / "fetch_market.py").unlink()
        result = self.run_wrapper()

        self.assertEqual(result.returncode, 78)
        self.assertIn("market fetch helper unavailable", result.stderr)

    def test_missing_runtime_root_fails_closed(self):
        env = os.environ.copy()
        env["SOREN_ROOT"] = str(Path(self.tmp.name) / "missing")
        result = subprocess.run(
            ["bash", str(self.canonical / "fetch_market.sh")],
            cwd=self.runtime,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

        self.assertEqual(result.returncode, 78)
        self.assertIn("SOREN_ROOT unavailable", result.stderr)

    def test_default_runtime_is_canonical_script_directory(self):
        env = os.environ.copy()
        env.pop("SOREN_ROOT", None)
        result = subprocess.run(
            ["bash", str(self.canonical / "fetch_market.sh")],
            cwd=self.runtime,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("cwd=" + os.path.realpath(self.canonical), result.stdout)
        self.assertIn("soren_root=" + os.path.realpath(self.canonical), result.stdout)


if __name__ == "__main__":
    unittest.main()
