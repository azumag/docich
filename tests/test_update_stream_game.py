from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
GOOD_TOKEN = "dummy-test-token-not-a-secret"


class UpdateStreamGameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.canonical = base / "canonical"
        self.runtime = base / "runtime"
        (self.canonical / "lib").mkdir(parents=True)
        (self.runtime / "lib").mkdir(parents=True)
        (self.runtime / "games").mkdir()
        shutil.copy2(ROOT / "update_stream_game.sh", self.canonical / "update_stream_game.sh")
        shutil.copy2(ROOT / "lib/curl_secure.sh", self.canonical / "lib/curl_secure.sh")
        shutil.copy2(ROOT / "lib/curl_secure.sh", self.runtime / "lib/curl_secure.sh")
        shutil.copy2(ROOT / "lib/stream_title_public.py", self.runtime / "lib/stream_title_public.py")
        (self.runtime / "lib/stream_title_sync.py").write_text(
            "import os, sys\n"
            "with open(os.environ['SYNC_LOG'], 'a', encoding='utf-8') as f:\n"
            "    f.write(' '.join(sys.argv[1:]) + '\\n')\n",
            encoding="utf-8",
        )
        (self.runtime / "games/robots.toml").write_text(
            "[game]\nname = \"robots\"\ntitle = \"Robots\"\nadapter = \"cli\"\n\n"
            "[twitch]\ncategory_id = \"11585\"\ncategory_name = \"Robots\"\n"
            "title_prefix = \"[Robots]\"\ntags = [\"RTA\", \"Speedrun\"]\n",
            encoding="utf-8",
        )
        (self.runtime / "prompts").mkdir()
        (self.runtime / "prompts/viewer_title.md").write_text("# empty\n", encoding="utf-8")
        (self.runtime / "title.txt").write_text("old", encoding="utf-8")
        (self.runtime / "game_id.txt").write_text("1", encoding="utf-8")
        (self.runtime / "game_name.txt").write_text("Old", encoding="utf-8")
        (self.runtime / "tags.txt").write_text("", encoding="utf-8")
        (self.runtime / "owner.txt").write_text("test-bid", encoding="utf-8")
        (self.runtime / "curl").write_text(
            r'''#!/bin/bash
config=$(cat)
printf '%s\n' "$config" >> curl_configs.txt
printf '%s\n' "$@" >> curl_argv_all.txt
url="" method="GET" body="" out="" want_code=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -w) want_code=1; shift 2 ;;
    -X) method="$2"; shift 2 ;;
    -d) body="$2"; shift 2 ;;
    http*) url="$1"; shift ;;
    *) shift ;;
  esac
done
emit() {
  if [ -n "$out" ]; then printf '%s' "$1" >"$out"; else printf '%s' "$1"; fi
  if [ "$want_code" = "1" ]; then printf '%s' "${2:-200}"; fi
}
case "$url" in
  *oauth2/validate*)
    if [ -f invalid_scope ]; then
      printf '{"client_id":"cid","login":"tester","user_id":"%s","scopes":[]}' "$(cat owner.txt)"
    else
      printf '{"client_id":"cid","login":"tester","user_id":"%s","scopes":["channel:manage:broadcast"]}' "$(cat owner.txt)"
    fi ;;
  *helix/channels*)
    if [ "$method" = "PATCH" ]; then
      printf '%s\n' "$@" >> patch_argv_lines.txt
      printf '%s' "$body" > patch_body.json
      printf '1' >> patch_count.txt
      emit '' 204
    else
      tags_json="$(cat tags.txt 2>/dev/null)"
      if [ -n "$tags_json" ]; then tag_field=',"tags":'"$tags_json"; else tag_field=''; fi
      emit '{"data":[{"title":"'"$(cat title.txt)"'","game_id":"'"$(cat game_id.txt)"'","game_name":"'"$(cat game_name.txt)"'"'"$tag_field"'}]}'
    fi ;;
  *helix/games*)
    emit '{"data":[{"id":"11585","name":"Robots"}]}' ;;
  *helix/search/categories*)
    emit '{"data":[{"id":"11585","name":"Robots"},{"id":"313473","name":"Robots Love Ice Cream"}]}' ;;
  *) emit '{"message":"unexpected"}' ;;
esac
''',
            encoding="utf-8",
        )
        (self.runtime / "curl").chmod(0o755)
        self.sync_log = self.runtime / "sync.log"
        self.env = dict(os.environ)
        self.env.update({
            "PATH": str(self.runtime) + os.pathsep + str(Path(sys.executable).parent) + os.pathsep + self.env.get("PATH", ""),
            "SOREN_ROOT": str(self.runtime),
            "TWITCH_BROADCASTER_ID": "test-bid",
            "TWITCH_GAME_TOKEN": GOOD_TOKEN,
            "STREAM_DAY_EPOCH": "2026-03-14",
            "STREAM_DAY_TZ": "Asia/Tokyo",
            "SYNC_LOG": str(self.sync_log),
        })

    def run_script(self, *args, env_extra=None):
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            ["bash", str(self.canonical / "update_stream_game.sh"), *args],
            cwd=self.runtime,
            env=env,
            text=True,
            capture_output=True,
        )

    def base_args(self):
        return ("--game", "robots", "--games-dir", str(self.runtime / "games"))

    def test_dry_run_composes_public_day_title_without_game_prefix(self):
        result = self.run_script(*self.base_args(), "--strategy", "root継続", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"^\[day\d+\] AIたちがゲーム・ニュース・会話に挑戦する実験配信 root継続\n$")
        self.assertNotIn("[Robots]", result.stdout)
        self.assertFalse((self.runtime / "patch_count.txt").exists())
        self.assertTrue((self.runtime / "tmp/state").is_dir())
        self.assertFalse((self.canonical / "tmp").exists())

    def test_patch_body_and_credentials_use_stdin_config_not_argv(self):
        result = self.run_script(
            *self.base_args(), "--strategy", "root継続",
            env_extra={"TWITCH_API_CONNECT_TIMEOUT_SEC": "6", "TWITCH_API_MAX_TIME_SEC": "17"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads((self.runtime / "patch_body.json").read_text(encoding="utf-8"))
        self.assertEqual(body["game_id"], "11585")
        self.assertEqual(body["tags"], ["AI", "自動プレイ", "automation", "ニュース", "RTA", "Speedrun"])
        self.assertTrue(body["title"].startswith("[day"), body)
        argv_text = (self.runtime / "curl_argv_all.txt").read_text(encoding="utf-8")
        configs = (self.runtime / "curl_configs.txt").read_text(encoding="utf-8")
        self.assertNotIn(GOOD_TOKEN, argv_text)
        self.assertIn("Authorization: Bearer " + GOOD_TOKEN, configs)
        self.assertIn("Client-Id: cid", configs)
        self.assertIn("--connect-timeout\n6\n", argv_text)
        self.assertIn("--max-time\n17\n", argv_text)

    def test_value_option_at_end_fails_instead_of_looping(self):
        for args in (("--game",), ("--tag",), ("--resolve",)):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("requires a value", result.stderr)


    def test_update_keeps_baseline_tags_when_game_has_no_additional_tags(self):
        (self.runtime / "games/robots.toml").write_text(
            "[game]\nname = \"robots\"\nadapter = \"cli\"\n\n"
            "[twitch]\ncategory_id = \"11585\"\ncategory_name = \"Robots\"\n"
            "title_prefix = \"[Robots]\"\n",
            encoding="utf-8",
        )
        result = self.run_script(*self.base_args())
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads((self.runtime / "patch_body.json").read_text(encoding="utf-8"))
        self.assertEqual(body["tags"], ["AI", "自動プレイ", "automation", "ニュース"])

    def test_game_tags_are_additional_and_baseline_duplicates_are_not_repeated(self):
        (self.runtime / "games/robots.toml").write_text(
            "[game]\nname = \"robots\"\nadapter = \"cli\"\n\n"
            "[twitch]\ncategory_id = \"11585\"\ncategory_name = \"Robots\"\n"
            "title_prefix = \"[Robots]\"\ntags = [\"AI\", \"RTA\"]\n",
            encoding="utf-8",
        )
        result = self.run_script(*self.base_args())
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads((self.runtime / "patch_body.json").read_text(encoding="utf-8"))
        self.assertEqual(body["tags"], ["AI", "自動プレイ", "automation", "ニュース", "RTA"])


    def test_cli_tags_are_additional_for_synthetic_views(self):
        result = self.run_script(
            "--category-id", "11585", "--category-name", "Robots",
            "--tag", "特別企画", "--tag", "AI",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads((self.runtime / "patch_body.json").read_text(encoding="utf-8"))
        self.assertEqual(body["tags"], ["AI", "自動プレイ", "automation", "ニュース", "特別企画"])

    def test_duplicate_cli_tags_are_rejected(self):
        result = self.run_script(
            "--category-id", "11585", "--tag", "特別企画", "--tag", "特別企画", "--dry-run",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("--tag must not contain duplicates", result.stderr)

    def test_title_only_preserves_current_category(self):
        (self.runtime / "game_id.txt").write_text("999", encoding="utf-8")
        result = self.run_script(*self.base_args(), "--title-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        body = json.loads((self.runtime / "patch_body.json").read_text(encoding="utf-8"))
        self.assertEqual(body["game_id"], "999")
        self.assertNotIn("tags", body)

    def test_verify_match_and_mismatch(self):
        result = self.run_script("--verify", *self.base_args())
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.runtime / "games/robots.toml").write_text(
            "[game]\nname = \"robots\"\nadapter = \"cli\"\n\n"
            "[twitch]\ncategory_id = \"11585\"\ncategory_name = \"Wrong\"\n",
            encoding="utf-8",
        )
        result = self.run_script("--verify", *self.base_args())
        self.assertEqual(result.returncode, 5, result.stderr)

    def test_resolve_lists_candidates_without_patch(self):
        result = self.run_script("--resolve", "Robots")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("11585 | Robots", result.stdout)
        self.assertFalse((self.runtime / "patch_count.txt").exists())

    def test_missing_broadcast_scope_is_rejected(self):
        (self.runtime / "invalid_scope").write_text("1", encoding="utf-8")
        result = self.run_script(*self.base_args(), "--dry-run")
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertNotIn(GOOD_TOKEN, result.stderr)

    def test_missing_curl_secure_helper_fails_closed(self):
        (self.runtime / "lib/curl_secure.sh").unlink()
        result = self.run_script(*self.base_args(), "--dry-run")
        self.assertEqual(result.returncode, 78)
        self.assertEqual(result.stdout, "")
        self.assertIn("curl secure helper unavailable", result.stderr)

    def test_shell_syntax(self):
        result = subprocess.run(["bash", "-n", str(ROOT / "update_stream_game.sh")], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
