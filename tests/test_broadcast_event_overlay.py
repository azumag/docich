"""The shared event-overlay renderer must operate without Soviet game code."""
import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "src" / "docich" / "broadcast_event_overlay.py"
SPEC = importlib.util.spec_from_file_location("docich_event_overlay", RENDERER)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class BroadcastEventOverlayTests(unittest.TestCase):
    def test_reusable_renderer_preserves_toast_work_and_generation_indicator_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / "events.jsonl"
            out = root / "overlay.html"
            work = root / "work.json"
            comment = root / "comment_state"
            events.write_text(
                '{"ts":99,"category":"system","title":"fresh-title","body":"fresh-body"}\n'
                '{"ts":1,"category":"system","title":"stale-title","body":"stale-body"}\n',
                encoding="utf-8",
            )
            work.write_text(
                '{"active":true,"ts":90,"title":"work-title","body":"work-body"}',
                encoding="utf-8",
            )
            comment.write_text("generating:comment:98\n", encoding="utf-8")
            env = {
                "EVENT_OVERLAY_STATE_BASE": str(root),
                "EVENT_OVERLAY_COMMENT_GEN_STATE": str(comment),
                "EVENT_OVERLAY_RADIO_STATE": str(root / "missing-radio"),
                "EVENT_OVERLAY_SAY_QUEUE_DIR": str(root / "missing-say"),
                "EVENT_OVERLAY_SPEAKING_STATE_FILE": "",
                "SPEAKING_STATE_FILE": "",
                "CODEX_WORK_OVERLAY_STALE_SEC": "3600",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                MODULE.render_event_overlay(events, out, keep=180, visible_sec=18, work_state_path=work, now=100)
            html = out.read_text(encoding="utf-8")
            self.assertIn("fresh-title", html)
            self.assertNotIn("stale-title", html)
            self.assertIn("work-title", html)
            self.assertIn("コメント生成中", html)
            self.assertIn('http-equiv="refresh" content="2"', html)
            self.assertIn("const VISIBLE_SEC = 18;", html)
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o644)

    def test_say_queue_is_projected_as_reading_not_say_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / "events.jsonl"
            out = root / "overlay.html"
            say_dir = root / "say-queue"
            say_dir.mkdir()
            events.write_text("", encoding="utf-8")
            (say_dir / "current_source").write_text(
                f"{os.getpid()}|playing|source|98|comment:reply\n",
                encoding="utf-8",
            )
            env = {
                "EVENT_OVERLAY_STATE_BASE": str(root),
                "EVENT_OVERLAY_COMMENT_GEN_STATE": str(root / "missing-comment"),
                "EVENT_OVERLAY_RADIO_STATE": str(root / "missing-radio"),
                "EVENT_OVERLAY_SAY_QUEUE_DIR": str(say_dir),
                "EVENT_OVERLAY_SPEAKING_STATE_FILE": "",
                "SPEAKING_STATE_FILE": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                indicators = MODULE.read_gen_indicators(100)
                MODULE.render_event_overlay(events, out, keep=180, visible_sec=18, now=100)
            self.assertEqual(len(indicators), 1)
            self.assertEqual(indicators[0]["key"], "say")
            self.assertEqual(indicators[0]["label"], "読み上げ中 (コメント)")
            self.assertEqual(indicators[0]["phase"], "playing")
            html = out.read_text(encoding="utf-8")
            self.assertIn("読み上げ中", html)
            self.assertNotIn("Say生成中", html)
            self.assertIn("if (['comment', 'say'].includes(String(g.key || ''))) continue;", html)
            self.assertNotIn("bannerGen", html)

    def test_live_speaking_marker_keeps_long_playback_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            say_dir = root / "say-queue"
            state_dir = root / "tmp/state"
            say_dir.mkdir()
            state_dir.mkdir(parents=True)
            (state_dir / "speaking.json").write_text(
                '{"speaking":true,"since":10,"reason":"tts:comment","pid":%d,"token":"t"}\n' % os.getpid(),
                encoding="utf-8",
            )
            (say_dir / "current_source").write_text(
                "99999999|playing|source|1199|comment:reply\n",
                encoding="utf-8",
            )
            env = {
                "EVENT_OVERLAY_STATE_BASE": str(root),
                "EVENT_OVERLAY_COMMENT_GEN_STATE": str(root / "missing-comment"),
                "EVENT_OVERLAY_RADIO_STATE": str(root / "missing-radio"),
                "EVENT_OVERLAY_SAY_QUEUE_DIR": str(say_dir),
                "EVENT_OVERLAY_SPEAKING_STATE_FILE": "",
                "SPEAKING_STATE_FILE": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                indicators = MODULE.read_gen_indicators(1200)
            self.assertEqual(len(indicators), 1)
            self.assertEqual(indicators[0]["key"], "say")
            self.assertEqual(indicators[0]["label"], "読み上げ中 (コメント)")
            self.assertEqual(indicators[0]["phase"], "playing")
            self.assertEqual(indicators[0]["ts"], 10)

    def test_dead_speaking_marker_does_not_create_a_ghost(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            say_dir = root / "say-queue"
            state_dir = root / "tmp/state"
            say_dir.mkdir()
            state_dir.mkdir(parents=True)
            (state_dir / "speaking.json").write_text(
                '{"speaking":true,"since":1190,"reason":"tts:comment","pid":99999999,"token":"t"}\n',
                encoding="utf-8",
            )
            env = {
                "EVENT_OVERLAY_STATE_BASE": str(root),
                "EVENT_OVERLAY_COMMENT_GEN_STATE": str(root / "missing-comment"),
                "EVENT_OVERLAY_RADIO_STATE": str(root / "missing-radio"),
                "EVENT_OVERLAY_SAY_QUEUE_DIR": str(say_dir),
                "EVENT_OVERLAY_SPEAKING_STATE_FILE": "",
                "SPEAKING_STATE_FILE": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                indicators = MODULE.read_gen_indicators(1200)
            self.assertEqual(indicators, [])

    def test_speaking_indicator_reads_generation_meta_for_live_playback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            say_dir = root / "say-queue"
            state_dir = root / "tmp/state"
            queue = root / "tmp/.comment_queue"
            say_dir.mkdir()
            state_dir.mkdir(parents=True)
            queue.mkdir(parents=True)
            content = queue / "comment_1_hanjuku_commentary.playing"
            content.write_text("本文\n", encoding="utf-8")
            (queue / "comment_1_hanjuku_commentary.meta.json").write_text(
                '{"model":"amd-api:DeepSeek-V4.1-Flash","corner":"hanjuku_commentary"}\n',
                encoding="utf-8",
            )
            (state_dir / "speaking.json").write_text(
                '{"speaking":true,"since":10,"reason":"tts","pid":%d}\n' % os.getpid(),
                encoding="utf-8",
            )
            (say_dir / "current_source").write_text(
                f"99999999|playing|{content}|1199|hanjuku_commentary\n",
                encoding="utf-8",
            )
            env = {
                "EVENT_OVERLAY_STATE_BASE": str(root),
                "EVENT_OVERLAY_COMMENT_GEN_STATE": str(root / "missing-comment"),
                "EVENT_OVERLAY_RADIO_STATE": str(root / "missing-radio"),
                "EVENT_OVERLAY_SAY_QUEUE_DIR": str(say_dir),
                "EVENT_OVERLAY_SPEAKING_STATE_FILE": "",
                "SPEAKING_STATE_FILE": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                indicators = MODULE.read_gen_indicators(1200)
            self.assertEqual(
                indicators[0]["label"],
                "読み上げ中 (半熟英雄実況 / Direct HTTP amd-api DeepSeek-V4.1-Flash)",
            )
            self.assertEqual(indicators[0]["speech_kind"], "半熟英雄実況")
            self.assertEqual(indicators[0]["generation_provider"], "Direct HTTP amd-api")
            self.assertEqual(indicators[0]["generation_model"], "DeepSeek-V4.1-Flash")

    def test_corner_labels_cover_common_python_corners(self):
        self.assertEqual(MODULE._corner_label("crypto_paper"), "PAPERコーナー")
        self.assertEqual(MODULE._corner_label("tsuitate:review"), "AI衝立将棋")
        self.assertEqual(MODULE._corner_label("trpg:scene"), "TRPG")
        self.assertEqual(MODULE._corner_label("pr_merge_report.0123456789abcdef"), "マージ報告")

    def test_speaking_indicator_marks_cli_agent_generation(self):
        self.assertEqual(
            MODULE._generation_label("opencode-go:deepseek-v4.1-flash"),
            "coding agent opencode-go deepseek-v4.1-flash",
        )
        self.assertEqual(
            MODULE._generation_label("cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214"),
            "Direct HTTP cloudflare-api deepseek-v4.1-flash-1214",
        )
        self.assertEqual(
            MODULE._generation_parts("opencode-go:deepseek-v4.1-flash"),
            ("coding agent opencode-go", "deepseek-v4.1-flash"),
        )
        self.assertEqual(
            MODULE._generation_parts("cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214"),
            ("Direct HTTP cloudflare-api", "deepseek-v4.1-flash-1214"),
        )

    def test_standalone_cli_renders_without_submodule(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root / "events.jsonl"
            output = root / "overlay.html"
            events.write_text(
                '{"ts":4102444800,"category":"system","title":"cli-ready","body":"ok"}\n',
                encoding="utf-8",
            )
            cmd = [sys.executable, str(RENDERER), str(events), str(output), "10", "18"]
            env = dict(os.environ, EVENT_OVERLAY_STATE_BASE=str(root),
                       EVENT_OVERLAY_COMMENT_GEN_STATE="", EVENT_OVERLAY_RADIO_STATE="",
                       EVENT_OVERLAY_SAY_QUEUE_DIR="")
            result = subprocess.run(cmd, cwd=root, env=env, text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("cli-ready", output.read_text(encoding="utf-8"))

    def test_work_indicator_stays_recent_and_expires_after_updates_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "work.json"
            path.write_text('{"active":true,"ts":100,"title":"調査中"}', encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_WORK_OVERLAY_STALE_SEC": "60"}):
                item = MODULE.read_work_indicator(path, now=160)
            self.assertEqual(item["title"], "調査中")
            self.assertTrue(path.exists())
            with mock.patch.dict(os.environ, {"CODEX_WORK_OVERLAY_STALE_SEC": "60"}):
                self.assertIsNone(MODULE.read_work_indicator(path, now=161))
            self.assertFalse(path.exists())

    def test_work_indicator_invalid_timestamp_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "work.json"
            path.write_text('{"active":true,"title":"調査中"}', encoding="utf-8")
            self.assertIsNone(MODULE.read_work_indicator(path, now=100))
            self.assertFalse(path.exists())

    def test_work_indicator_and_chat_style_contract_stays_in_canonical_renderer(self):
        text = RENDERER.read_text(encoding="utf-8")
        self.assertIn("read_work_indicator", text)
        self.assertIn("work-indicator", text)
        self.assertIn("システム自動分析・修正作業中", text)
        self.assertIn(".toast.chat .title", text)
        self.assertIn(".toast.chat .body", text)
        self.assertIn("font-size: 22px", text)


if __name__ == "__main__":
    unittest.main()
