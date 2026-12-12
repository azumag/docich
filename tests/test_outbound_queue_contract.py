import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
OUTBOUND = ROOT / "lib" / "outbound_queue.sh"


class OutboundQueueShellContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.env = os.environ.copy()
        for name in list(self.env):
            if name.startswith(("OUTBOUND_CHAT_", "YOUTUBE_", "TMP_DEBUG_", "COMMENT_")):
                self.env.pop(name)
        self.env.update(
            OUTBOUND_CHAT_QUEUE_DIR=str(self.work / "outbound queue"),
            COMMENT_QUEUE_DIR=str(self.work / "comment queue"),
            OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC="30",
            COMMENT_AUDIO_DEDUP_TTL_SEC="30",
            OUTBOUND_CHAT_YOUTUBE_MIRROR_ENABLED="0",
            YOUTUBE_CHAT_SEND_ENABLED="0",
            TMP_DEBUG_DIR=str(self.work / "debug"),
            TWITCH_LOG=str(self.work / "twitch.log"),
        )
        self.write_script(
            "twitch_chat.sh",
            '[ "$1" = send ]\nprintf "%s\\n" "$2" >> "$TWITCH_LOG"\n',
        )

    def write_script(self, name, body):
        script = self.work / name
        script.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8")
        script.chmod(0o755)

    def shell(self, command, *args):
        return subprocess.run(
            ["bash", "-c", f'source {str(OUTBOUND)!r}; ' + command, "test", *map(str, args)],
            cwd=self.work,
            env=self.env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )

    def test_chat_enqueue_dedupes_same_source_priority_body_and_accepts_distinct_delivery_keys(self):
        result = self.shell(
            "enqueue_chat_message same source 5 key1; "
            "enqueue_chat_message same source 5 key1; "
            "enqueue_chat_message same source 5 key2"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        pending = list((self.work / "outbound queue" / "pending").glob("*.msg"))
        self.assertEqual(len(pending), 2)
        self.assertTrue(all(path.read_text(encoding="utf-8").strip() == "same" for path in pending))

    def test_chat_pause_marker_suppresses_enqueue_without_error(self):
        (self.work / "tmp" / "state").mkdir(parents=True)
        (self.work / "tmp" / "state" / "chat_worker.paused").touch()
        result = self.shell("enqueue_chat_message paused source 5")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(list((self.work / "outbound queue" / "pending").glob("*.msg")))

    def test_consume_retries_failed_send_and_then_succeeds(self):
        self.write_script(
            "twitch_chat.sh",
            '[ "$1" = send ]\n'
            'if [ ! -f "$TWITCH_LOG.failed" ]; then touch "$TWITCH_LOG.failed"; echo nope >&2; exit 42; fi\n'
            'printf "%s\\n" "$2" >> "$TWITCH_LOG"\n',
        )
        result = self.shell(
            "enqueue_chat_message hello source 5 key-once; "
            "! outbound_queue_consume_once; "
            "outbound_queue_consume_once"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "twitch.log").read_text(encoding="utf-8").splitlines(), ["hello"])
        self.assertFalse(list((self.work / "outbound queue" / "pending").glob("*.msg")))
        self.assertEqual(len(list((self.work / "outbound queue" / "sent").glob("*.msg"))), 1)

    def test_audio_enqueue_capacity_defers_over_count_and_reports_result(self):
        result = self.shell(
            "COMMENT_AUDIO_MAX_COUNT=1 COMMENT_AUDIO_HIGH_WATERMARK_PCT=100 COMMENT_AUDIO_LOW_WATERMARK_PCT=0; "
            "enqueue_audio_text one weather; first=$COMMENT_AUDIO_ENQUEUE_RESULT; "
            "enqueue_audio_text two weather; second=$COMMENT_AUDIO_ENQUEUE_RESULT; "
            "printf '%s %s' \"$first\" \"$second\""
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "accepted deferred")
        self.assertEqual(len(list((self.work / "comment queue").glob("comment_*.txt"))), 1)

    def test_youtube_split_preserves_multibyte_message_and_byte_budget(self):
        message = (
            "アルマムーン城への進出を狙い、アンディーブ将軍を出撃させました。"
            "ジョンリギ城ではバジルとの戦闘に勝っています。"
            "その一方でナキューメラ城の失陥が確認されました。"
        )
        result = self.shell('_outbound_chat_split_utf8 "$1" 90', message)
        self.assertEqual(result.returncode, 0, result.stderr)
        parts = result.stdout.splitlines()
        self.assertEqual("".join(parts), message)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part.encode("utf-8")) <= 90 for part in parts))

    def test_audio_enqueue_requires_runtime_fence_only_for_runtime_bound_sources(self):
        result = self.shell("enqueue_audio_text ordinary old_source")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list((self.work / "comment queue").glob("*.txt"))), 1)

        result = self.shell("enqueue_audio_text unfenced hanjuku_commentary")
        self.assertNotEqual(result.returncode, 0)

    def test_audio_enqueue_publishes_valid_fence_before_text(self):
        fence_json = json.dumps(
            {
                "game": "hanjuku-hero",
                "runtime_id": "g3-abcdef",
                "generation": 3,
                "lease_id": "lease-3",
                "expires_at": time.time() + 100,
            },
            separators=(",", ":"),
        )
        result = self.shell('enqueue_audio_text text hanjuku_commentary 7 "$1" scope-1', fence_json)
        self.assertEqual(result.returncode, 0, result.stderr)
        target, = (self.work / "comment queue").glob("*.txt")
        sidecar = Path(str(target.with_suffix("")) + ".runtime_fence.json")
        if not sidecar.exists():
            sidecar = Path(str(target)[:-4] + ".runtime_fence.json")
        self.assertTrue(sidecar.exists())
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8"))["game"], "hanjuku-hero")
        self.assertTrue(Path(str(target) + ".speaker").exists())

    def test_runtime_scoped_audio_dedupe_allows_later_scope_but_repeats_same_scope_once(self):
        fence_json = json.dumps(
            {
                "game": "trpg-view",
                "runtime_id": "g7-abcdef12",
                "generation": 1,
                "lease_id": "lease-1",
                "expires_at": time.time() + 100,
            },
            separators=(",", ":"),
        )
        result = self.shell(
            'enqueue_audio_text same trpg:scene "" "$1" scene-1; '
            'enqueue_audio_text same trpg:scene "" "$1" scene-1; '
            'enqueue_audio_text same trpg:scene "" "$1" scene-2',
            fence_json,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list((self.work / "comment queue").glob("*.txt"))), 2)


if __name__ == "__main__":
    unittest.main()
