#!/usr/bin/env python3
"""Implementation-home versus runtime-root separation for OpenCode retention."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OpencodeRetentionPathTests(unittest.TestCase):
    def make_impl(self, base: Path) -> Path:
        impl = base / "impl"
        lib = impl / "lib"
        lib.mkdir(parents=True)
        for name in (
            "opencode_db_retention.sh",
            "opencode_db_retention.py",
            "opencode_rotation_gate_exec.sh",
        ):
            shutil.copy2(ROOT / "lib" / name, lib / name)
        return impl

    def test_shell_uses_canonical_python_but_runtime_state_root(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            base = Path(tmp_raw)
            impl = self.make_impl(base)
            runtime = base / "runtime"
            decoy = runtime / "lib" / "opencode_db_retention.py"
            decoy.parent.mkdir(parents=True)
            decoy.write_text("raise SystemExit(99)\n", encoding="utf-8")
            db = base / "opencode.db"
            con = sqlite3.connect(db)
            con.execute("create table session(id text primary key, time_created integer)")
            now = int(time.time() * 1000)
            con.execute("insert into session values ('old', ?)", (now - 10 * 86400000,))
            con.execute("insert into session values ('new', ?)", (now - 86400000,))
            con.commit()
            con.close()
            env = os.environ.copy()
            env["ELOOP_LIB_DIR"] = str(runtime)
            env["OPENCODE_ROTATION_GATE_WAIT_SEC"] = "5"
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    f'source "{impl / "lib" / "opencode_db_retention.sh"}" && _opencode_db_retention_rotate 3 "{db}"',
                ],
                text=True,
                capture_output=True,
                timeout=15,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            con = sqlite3.connect(db)
            rows = [row[0] for row in con.execute("select id from session order by id")]
            con.close()
            self.assertEqual(rows, ["new"])
            self.assertTrue((runtime / "tmp" / "state" / "opencode_db_retention.json").is_file())

    def test_exec_wrapper_uses_soren_runtime_gate_when_delegated(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            base = Path(tmp_raw)
            impl = self.make_impl(base)
            runtime = base / "runtime"
            env = os.environ.copy()
            env.pop("ELOOP_LIB_DIR", None)
            env["SOREN_ROOT"] = str(runtime)
            result = subprocess.run(
                ["bash", str(impl / "lib" / "opencode_rotation_gate_exec.sh"), "echo", "ran"],
                text=True,
                capture_output=True,
                timeout=10,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "ran\n")
            self.assertTrue((runtime / "tmp" / "state" / ".opencode_rotation_gate.lock").is_file())
            self.assertFalse((impl / "tmp" / "state" / ".opencode_rotation_gate.lock").exists())


if __name__ == "__main__":
    unittest.main()
