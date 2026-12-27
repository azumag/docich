from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GOOD_TOKEN = "dummy-test-token-not-a-secret"


def viewer_candidate(
    title="AIの取引コーナーからゲームへ、画面切替を改善",
    status="deployed",
    generated_at=None,
    valid_scope=None,
) -> str:
    if generated_at is None:
        from datetime import datetime, timezone
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        f"viewer_title: {title}",
        "rationale: test evidence",
        f"status: {status}",
        f"generated_at: {generated_at}",
    ]
    if valid_scope is not None:
        lines.append(f"valid_scope: {valid_scope}")
    return "\n".join(lines) + "\n"


class UpdateStreamTitleDayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.canonical = base / "canonical"
        self.runtime = base / "runtime"
        (self.canonical / "lib").mkdir(parents=True)
        (self.runtime / "lib").mkdir(parents=True)
        shutil.copy2(ROOT / "update_stream_title_day.sh", self.canonical / "update_stream_title_day.sh")
        shutil.copy2(ROOT / "lib/curl_secure.sh", self.canonical / "lib/curl_secure.sh")
        shutil.copy2(ROOT / "lib/curl_secure.sh", self.runtime / "lib/curl_secure.sh")
        shutil.copy2(ROOT / "lib/stream_title_public.py", self.runtime / "lib/stream_title_public.py")
        (self.runtime / "lib/stream_title_sync.py").write_text(
            "import os, sys\n"
            "with open(os.environ['SYNC_SKIP_LOG'], 'a', encoding='utf-8') as f:\n"
            "    f.write(' '.join(sys.argv[1:]) + '\\n')\n",
            encoding="utf-8",
        )
        (self.runtime / "owner.txt").write_text("123", encoding="utf-8")
        (self.runtime / "title.txt").write_text("Keep Title DAY 177 intact", encoding="utf-8")
        (self.runtime / "curl").write_text(
            r'''#!/bin/bash
config=$(cat)
printf '%s\n' "$config" >> curl_configs.txt
case "$*" in
 *oauth2/validate*)
  case "$config" in
  *"Authorization: OAuth bad"*) printf '{"client_id":"app","user_id":"%s","scopes":[]}' "$(cat owner.txt)" ;;
  *) printf '{"client_id":"app","user_id":"%s","scopes":["channel:manage:broadcast"]}' "$(cat owner.txt)" ;;
  esac
  ;;
 *"-X PATCH"*)
  printf '%s\n' "$*" >> patch_args.txt
  if [ -f patch_fail ]; then
    printf '{"error":"patch failed"}' > /dev/null
    printf '500'
  else
    printf '204'
  fi
  ;;
 *)
  if [ -f channel_failure ]; then
    printf '{"data":[]}'
  else
    printf '{"data":[{"title":"%s","game_name":"%s"}]}' "$(cat title.txt)" "$(cat game.txt 2>/dev/null)"
  fi
  ;;
esac
''',
            encoding="utf-8",
        )
        (self.runtime / "curl").chmod(0o755)
        self.skip_log = self.runtime / "skip.log"
        self.env = dict(os.environ)
        self.env.update({
            "PATH": str(self.runtime) + os.pathsep + self.env.get("PATH", ""),
            "SOREN_ROOT": str(self.runtime),
            "TWITCH_BROADCASTER_ID": "123",
            "TWITCH_TITLE_TOKEN": "",
            "TWITCH_PREDICTIONS_TOKEN": "bad",
            "TWITCH_BOT_TOKEN": GOOD_TOKEN,
            "SYNC_SKIP_LOG": str(self.skip_log),
        })

    def run_script(self, *args, env_extra=None):
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            ["bash", str(self.canonical / "update_stream_title_day.sh"), *args],
            cwd=self.runtime,
            env=env,
            text=True,
            capture_output=True,
        )

    def test_dry_run_normalizes_day_and_uses_runtime_files(self):
        (self.runtime / "prompts").mkdir()
        (self.runtime / "prompts/viewer_title.md").write_text("# empty\n", encoding="utf-8")
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^\[day\d+\] Keep Title intact\n$")
        self.assertNotIn(GOOD_TOKEN, result.stderr)
        self.assertTrue((self.runtime / "tmp/state").is_dir())
        self.assertFalse((self.canonical / "tmp").exists())

    def test_viewer_title_candidate_updates_body(self):
        (self.runtime / "prompts").mkdir()
        (self.runtime / "prompts/viewer_title.md").write_text(viewer_candidate(), encoding="utf-8")
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^\[day\d+\] AIの取引コーナーからゲームへ、画面切替を改善\n$")

    def test_twitch_read_failure_records_fixed_skip_reason(self):
        (self.runtime / "channel_failure").write_text("1", encoding="utf-8")
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertEqual(self.skip_log.read_text(encoding="utf-8"), "--record-skip twitch_read_failed\n")

    def test_wrong_broadcaster_is_rejected(self):
        (self.runtime / "owner.txt").write_text("999", encoding="utf-8")
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 3)

    def test_patch_credentials_use_stdin_config_not_argv(self):
        result = self.run_script("--force")
        self.assertEqual(result.returncode, 0, result.stderr)
        patch_args = (self.runtime / "patch_args.txt").read_text(encoding="utf-8")
        configs = (self.runtime / "curl_configs.txt").read_text(encoding="utf-8")
        self.assertNotIn(GOOD_TOKEN, patch_args)
        self.assertIn("Authorization: Bearer " + GOOD_TOKEN, configs)
        self.assertIn("Client-Id: app", configs)

    def test_patch_failure_records_fixed_skip_reason(self):
        (self.runtime / "patch_fail").write_text("1", encoding="utf-8")
        result = self.run_script("--force")
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertEqual(self.skip_log.read_text(encoding="utf-8"), "--record-skip twitch_update_failed\n")

    def test_show_mode_never_patches(self):
        result = self.run_script("--show")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.runtime / "patch_args.txt").exists())

    def test_missing_curl_secure_helper_fails_closed(self):
        (self.runtime / "lib/curl_secure.sh").unlink()
        result = self.run_script("--dry-run")
        self.assertEqual(result.returncode, 78)
        self.assertEqual(result.stdout, "")
        self.assertIn("curl secure helper unavailable", result.stderr)

    def test_shell_syntax(self):
        result = subprocess.run(["bash", "-n", str(ROOT / "update_stream_title_day.sh")], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
