"""Cross-repo delegation contract for comment classification (azumag/docich#882 / #829).

After ADR 0006 PR 16 (soviet_now#1077) the pin's ``broadcast/comment.sh`` is a
fail-closed delegation shim whose canonical implementation is this repo's
``scripts/comment/comment.sh``. Classification must never reappear as a local
implementation in the pin: no heuristic, no Jev transport, no rubric, no
fallback of its own. This test inspects the checked-out gitlink directly.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOVIET_NOW = ROOT / "games/soviet_now"

REMOVED = (
    "_classify_comments_heuristic",
    "_comment_normalize_classification_for_comments",
    "_normalize_comment_classification_json",
    "_comment_enforce_english_safety",
    "_extract_comment_classification_json",
    "_validate_comment_classification_json",
    "_classify_comments_with_edit_contract",
    "_is_valid_comment_classification_output",
)


class SorenCommentClassifierDelegationTests(unittest.TestCase):
    def setUp(self):
        if not (SOVIET_NOW / "broadcast/comment.sh").is_file():
            self.skipTest("games/soviet_now not checked out")

    def test_pin_comment_sh_is_a_delegation_shim_without_local_classifier(self):
        text = (SOVIET_NOW / "broadcast/comment.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/comment/comment.sh", text)
        for fn in REMOVED:
            self.assertNotIn(fn + "()", text, fn)
        self.assertNotIn("api.typesafe.ai", text)
        self.assertNotIn("comment_classifier_jev", text)

    def test_removed_classifier_assets_stay_removed_in_the_pin(self):
        for path in ("broadcast/comment_classifier_jev.sh", "lib/comment_classifier_jev.py",
                     "lib/comment_classifier_jev_report.py", "prompts/comment_classifier.md"):
            self.assertFalse((SOVIET_NOW / path).exists(), path)
        self.assertNotIn("comment_classifier_jev", (SOVIET_NOW / "eloop_lib.sh").read_text(encoding="utf-8"))

    def test_canonical_classification_lives_in_this_repo(self):
        canonical = (ROOT / "scripts/comment/comment.sh").read_text(encoding="utf-8")
        self.assertIn("_classify_comments", canonical)

    def test_worker_env_refresh_covers_the_keys_docich_reads(self):
        worker = (SOVIET_NOW / "workers/chat_worker.sh").read_text(encoding="utf-8")
        supervisor = (SOVIET_NOW / "start_all.sh").read_text(encoding="utf-8")
        refresh = supervisor.split("_refresh_chat_worker_env() {", 1)[1].split("\n}", 1)[0]
        for key in ("COMMENT_CLASSIFIER_BACKEND", "TYPESAFE_API_KEY",
                    "DOCICH_JEV_ROUTE", "DOCICH_JEV_VERCEL_API_KEY"):
            with self.subTest(key=key):
                self.assertIn(key, refresh)
        # The worker itself is a delegation shim now; the env coverage contract
        # moved into the canonical worker, which this repo owns.
        canonical_worker = (ROOT / "scripts/comment/chat_worker.sh").read_text(encoding="utf-8")
        for key in ("COMMENT_CLASSIFIER_BACKEND", "TYPESAFE_API_KEY"):
            with self.subTest(key=key, canonical=True):
                self.assertIn(key, canonical_worker)


if __name__ == "__main__":
    unittest.main()
