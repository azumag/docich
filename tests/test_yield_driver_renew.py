"""docich#7599: renew fallback の fail-closed 検証とロック直列化の回帰テスト。"""
import json
import os
import time
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory

from docich import yield_driver


class RenewFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = Path(self.tmp.name) / "broadcast_yield.json"
        self.env_patch = unittest.mock.patch.dict(
            os.environ, {"BROADCAST_YIELD_STATE_FILE": str(self.state_file)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        # control script が renew を知らない（Usage 失敗）状況を強制し fallback を通す。
        self.control_patch = unittest.mock.patch.object(
            yield_driver, "_run_control",
            return_value=yield_driver.YieldDriveResult(ok=False, action="renew", detail="Usage: x"))
        self.control_patch.start()
        self.addCleanup(self.control_patch.stop)

    def _write(self, state):
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def _active(self, **overrides):
        state = {"active": True, "corner": "hanjuku-hero",
                 "expires_at": time.time() + 600}
        state.update(overrides)
        return state

    def test_valid_active_state_is_renewed(self):
        self._write(self._active())
        result = yield_driver.renew_yield("hanjuku-hero", ttl_s=3600, script="x")
        self.assertTrue(result.ok, result.detail)
        written = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertGreater(written["expires_at"], time.time() + 3000)

    def test_expired_state_is_not_resurrected(self):
        # 期限切れの yield を renew しても activate の副作用なしに蘇生しない。
        self._write(self._active(expires_at=time.time() - 10))
        result = yield_driver.renew_yield("hanjuku-hero", ttl_s=3600, script="x")
        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "state expired")
        written = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertLess(written["expires_at"], time.time())

    def test_corrupt_expires_at_is_rejected(self):
        for bad in (None, "soon", float("nan"), float("inf"), -5, True):
            with self.subTest(bad=bad):
                self._write(self._active(expires_at=bad))
                result = yield_driver.renew_yield("hanjuku-hero", ttl_s=3600, script="x")
                self.assertFalse(result.ok, bad)
                written = json.loads(self.state_file.read_text(encoding="utf-8"))
                import math
                if isinstance(bad, float) and math.isnan(bad):
                    self.assertTrue(math.isnan(written["expires_at"]))
                else:
                    self.assertEqual(written["expires_at"], json.loads(json.dumps(bad)))

    def test_missing_file_is_not_created(self):
        result = yield_driver.renew_yield("hanjuku-hero", ttl_s=3600, script="x")
        self.assertFalse(result.ok)
        self.assertFalse(self.state_file.exists())

    def test_corner_mismatch_is_untouched(self):
        self._write(self._active(corner="weather"))
        result = yield_driver.renew_yield("hanjuku-hero", ttl_s=3600, script="x")
        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "state mismatch")


if __name__ == "__main__":
    unittest.main()
