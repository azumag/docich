import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "src" / "docich" / "outbound_queue_state.py"


class OutboundQueueProtocolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.queue = Path(self.tmp.name) / "queue"
        self.env = os.environ.copy()
        for key in list(self.env):
            if key.startswith("OUTBOUND_CHAT_"):
                self.env.pop(key)
        self.env.update(
            OUTBOUND_CHAT_ENQUEUE_DEDUP_TTL_SEC="30",
            OUTBOUND_CHAT_ITEM_TTL_SEC="3600",
            OUTBOUND_CHAT_LEASE_SEC="120",
            OUTBOUND_CHAT_MAX_COUNT="200",
            OUTBOUND_CHAT_MAX_BYTES=str(256 * 1024),
            OUTBOUND_CHAT_HIGH_WATERMARK_PCT="90",
            OUTBOUND_CHAT_LOW_WATERMARK_PCT="70",
        )

    def run_helper(self, *args, env=None, check=True):
        result = subprocess.run(
            ["python3", str(HELPER), *map(str, args)],
            env=self.env if env is None else env,
            text=True,
            capture_output=True,
            check=False,
        )
        if check and result.returncode != 0:
            self.fail(f"helper rc={result.returncode}: stdout={result.stdout!r} stderr={result.stderr!r}")
        return result

    def enqueue(self, message="hello", source="test", priority="5", key=""):
        args = [
            "enqueue", "--queue-dir", self.queue, "--message", message,
            "--source", source, "--priority", priority,
        ]
        if key:
            args += ["--delivery-key", key]
        return self.run_helper(*args)

    def meta_files(self):
        return list((self.queue / "meta").glob("*.json"))

    def load_only_meta(self):
        metas = self.meta_files()
        self.assertEqual(len(metas), 1)
        return json.loads(metas[0].read_text(encoding="utf-8"))

    def test_enqueue_writes_item_schema_and_reports_accepted_then_coalesced(self):
        result = self.enqueue("hello", "test_source", "3", "run-1")
        self.assertEqual(result.stdout.strip(), "accepted")
        pending = list((self.queue / "pending").glob("*.msg"))
        self.assertEqual(len(pending), 1)
        meta = self.load_only_meta()
        self.assertEqual(meta["id"], pending[0].name)
        self.assertEqual(meta["source"], "test_source")
        self.assertEqual(meta["priority"], 3)
        self.assertEqual(meta["ttl"], 3600.0)
        self.assertEqual(meta["coalesce_key"], "run-1")
        self.assertEqual(meta["state"], "pending")
        self.assertEqual(meta["owner"], "")
        self.assertEqual(meta["generation"], 1)
        self.assertEqual(meta["attempt"], 0)
        self.assertTrue(meta["idempotency_key"])

        duplicate = self.enqueue("hello", "test_source", "3", "run-1")
        self.assertEqual(duplicate.stdout.strip(), "coalesced")
        self.assertEqual(len(list((self.queue / "pending").glob("*.msg"))), 1)

    def test_claim_writes_owner_lease_and_finish_retry_then_dlq(self):
        self.enqueue("hello", key="attempts")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:1", "--lease-sec", 120).stdout.strip()
        self.assertTrue(item.endswith(".msg"))
        self.assertTrue((self.queue / "processing" / item).exists())
        lease = json.loads((self.queue / "processing" / (item + ".lease")).read_text(encoding="utf-8"))
        self.assertEqual(lease["owner"], "chat_worker:1")
        meta = self.load_only_meta()
        self.assertEqual(meta["state"], "processing")
        self.assertEqual(meta["owner"], "chat_worker:1")

        self.run_helper("finish", "--queue-dir", self.queue, "--item-id", item, "--owner", "chat_worker:1", "--outcome", "retry", "--max-attempts", 2)
        meta = self.load_only_meta()
        self.assertEqual(meta["state"], "pending")
        self.assertEqual(meta["attempt"], 1)
        self.assertTrue((self.queue / "pending" / item).exists())

        item_again = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:2", "--lease-sec", 120).stdout.strip()
        self.assertEqual(item_again, item)
        self.run_helper("finish", "--queue-dir", self.queue, "--item-id", item, "--owner", "chat_worker:2", "--outcome", "retry", "--max-attempts", 2)
        meta = self.load_only_meta()
        self.assertEqual(meta["state"], "dlq")
        self.assertEqual(meta["attempt"], 2)
        self.assertTrue((self.queue / "dlq" / item).exists())
        self.assertFalse((self.queue / "processing" / (item + ".lease")).exists())

    def test_stale_processing_lease_moves_to_unknown_and_is_never_reclaimed(self):
        self.enqueue("uncertain", key="unknown")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:dead", "--lease-sec", 1).stdout.strip()
        lease_path = self.queue / "processing" / (item + ".lease")
        lease = json.loads(lease_path.read_text(encoding="utf-8"))
        lease["expires_at"] = time.time() - 1
        lease_path.write_text(json.dumps(lease), encoding="utf-8")
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["lease_expires_at"] = time.time() - 1
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

        self.run_helper("reap", "--queue-dir", self.queue)
        self.assertTrue((self.queue / "unknown" / item).exists())
        self.assertEqual(self.load_only_meta()["state"], "unknown")
        claim = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:new", check=False)
        self.assertNotEqual(claim.returncode, 0)
        self.assertEqual(claim.stdout, "")
        self.assertTrue((self.queue / "unknown" / item).exists())


    def test_owner_finish_after_unknown_recovery_does_not_requeue(self):
        self.enqueue("uncertain", key="finish-after-unknown")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:dead", "--lease-sec", 1).stdout.strip()
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["state"] = "unknown"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        (self.queue / "unknown").mkdir(parents=True, exist_ok=True)
        (self.queue / "processing" / item).replace(self.queue / "unknown" / item)

        late_finish = self.run_helper(
            "finish", "--queue-dir", self.queue, "--item-id", item,
            "--owner", "chat_worker:dead", "--outcome", "retry", check=False,
        )
        self.assertNotEqual(late_finish.returncode, 0)
        self.assertTrue((self.queue / "unknown" / item).exists())
        self.assertFalse((self.queue / "pending" / item).exists())
        self.assertEqual(self.load_only_meta()["state"], "unknown")


    def test_crashed_claim_metadata_window_recovers_to_unknown_not_stuck(self):
        self.enqueue("crash-window", key="crash-window")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:crash", "--lease-sec", 1).stdout.strip()
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["state"] = "pending"
        meta["owner"] = ""
        meta["claimed_at"] = time.time() - 10
        meta["lease_expires_at"] = 0
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        (self.queue / "processing" / (item + ".lease")).unlink()

        self.run_helper("reap", "--queue-dir", self.queue)
        self.assertEqual(self.load_only_meta()["state"], "processing")
        meta = self.load_only_meta()
        meta["claimed_at"] = time.time() - 130
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        self.run_helper("reap", "--queue-dir", self.queue)
        self.assertEqual(self.load_only_meta()["state"], "unknown")
        self.assertTrue((self.queue / "unknown" / item).exists())


    def test_crashed_retry_finalize_returns_pending_item_to_claimable_state(self):
        self.enqueue("retry-crash", key="retry-crash")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:crash").stdout.strip()
        # Simulate kill after the payload was moved back to pending but before
        # the finish metadata write completed.
        (self.queue / "processing" / item).replace(self.queue / "pending" / item)
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["state"] = "processing"
        meta["lease_expires_at"] = time.time() + 100
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

        self.run_helper("reap", "--queue-dir", self.queue)
        self.assertEqual(self.load_only_meta()["state"], "pending")
        reclaimed = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:new")
        self.assertEqual(reclaimed.stdout.strip(), item)

    def test_expired_pending_moves_to_expired_without_send(self):
        self.enqueue("old", key="ttl")
        item_path = next((self.queue / "pending").glob("*.msg"))
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["enqueued_at"] = time.time() - 7200
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        self.run_helper("reap", "--queue-dir", self.queue)
        self.assertTrue((self.queue / "expired" / item_path.name).exists())
        self.assertEqual(self.load_only_meta()["state"], "expired")

    def test_capacity_defers_at_count_and_deferred_item_is_not_deduped(self):
        env = self.env.copy()
        env.update(OUTBOUND_CHAT_MAX_COUNT="1", OUTBOUND_CHAT_HIGH_WATERMARK_PCT="100", OUTBOUND_CHAT_LOW_WATERMARK_PCT="0")
        first = self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "one", "--source", "test", env=env)
        self.assertEqual(first.stdout.strip(), "accepted")
        second = self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "two", "--source", "test", env=env)
        self.assertEqual(second.stdout.strip(), "deferred")
        self.assertEqual(len(list((self.queue / "pending").glob("*.msg"))), 1)

        # The deferred item was never admitted, so its dedup marker must not
        # swallow a later retry after the queue drains.
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:1", env=env).stdout.strip()
        self.run_helper("finish", "--queue-dir", self.queue, "--item-id", item, "--owner", "chat_worker:1", "--outcome", "sent", env=env)
        retry = self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "two", "--source", "test", env=env)
        self.assertEqual(retry.stdout.strip(), "accepted")


    def test_capacity_defers_at_bytes_limit(self):
        env = self.env.copy()
        env.update(
            OUTBOUND_CHAT_MAX_COUNT="100",
            OUTBOUND_CHAT_MAX_BYTES="4",
            OUTBOUND_CHAT_HIGH_WATERMARK_PCT="100",
            OUTBOUND_CHAT_LOW_WATERMARK_PCT="0",
        )
        first = self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "one", "--source", "test", env=env)
        self.assertEqual(first.stdout.strip(), "accepted")
        second = self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "two", "--source", "test", env=env)
        self.assertEqual(second.stdout.strip(), "deferred")
        self.assertEqual(len(list((self.queue / "pending").glob("*.msg"))), 1)

    def test_status_reports_states_oldest_pressure_and_owner(self):
        env = self.env.copy()
        env.update(OUTBOUND_CHAT_MAX_COUNT="2", OUTBOUND_CHAT_HIGH_WATERMARK_PCT="50", OUTBOUND_CHAT_LOW_WATERMARK_PCT="10")
        self.run_helper("enqueue", "--queue-dir", self.queue, "--message", "one", "--source", "test", env=env)
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:9", env=env).stdout.strip()
        # Force one expired item for a nonzero terminal count.
        meta_path = next((self.queue / "meta").glob("*.json"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["state"] = "processing"
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
        status = self.run_helper("status", "--queue-dir", self.queue, env=env)
        payload = json.loads(status.stdout)
        self.assertEqual(payload["counts"]["processing"], 1)
        self.assertEqual(payload["owners"], ["chat_worker:9"])
        self.assertIn("max_count", payload["capacity"])
        summary = self.run_helper("summary", "--queue-dir", self.queue, env=env).stdout.strip()
        self.assertIn("proc=1", summary)
        self.assertIn("owner=chat_worker:9", summary)
        self.assertIn("pressure=", summary)
        self.assertIn("oldest=", summary)
        self.assertTrue((self.queue / "processing" / item).exists())

    def test_legacy_pending_defaults_to_priority_five_and_drains(self):
        pending = self.queue / "pending"
        pending.mkdir(parents=True)
        legacy = pending / "100_legacy-source.msg"
        legacy.write_text("legacy\n", encoding="utf-8")
        item = self.run_helper("claim", "--queue-dir", self.queue, "--owner", "chat_worker:legacy").stdout.strip()
        self.assertEqual(item, legacy.name)
        meta = self.load_only_meta()
        self.assertEqual(meta["priority"], 5)
        self.assertEqual(meta["ttl"], 0)
        self.assertTrue(meta["created_by_migration"])
        self.run_helper("finish", "--queue-dir", self.queue, "--item-id", item, "--owner", "chat_worker:legacy", "--outcome", "sent")
        self.assertTrue((self.queue / "sent" / legacy.name).exists())


if __name__ == "__main__":
    unittest.main()
