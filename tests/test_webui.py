import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import signal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich import speech  # noqa: E402
from docich import webui  # noqa: E402

# 実 HTTP fixture の共有ヘルパー (issue #2346)。PR #2340 で本ファイルに入れた
# 追跡つき server と後片付けの待ちを ``tests/_webui_http_fixture.py`` へ移した。
from _webui_http_fixture import (  # noqa: E402
    assert_no_stuck_handlers as _assert_no_stuck_handlers,
    shutdown_test_server as _shutdown_test_server,
    tracking_server_class as _tracking_server_class,
)

# Node の起動と JS 評価には CI の並列負荷を見込む。停止時の上限は維持する。
_NODE_TEST_TIMEOUT = 30


def _make_global(repo_root: Path) -> config.GlobalConfig:
    return config.load_global(repo_root)


def _write_env(soren_root: Path, content: str) -> None:
    soren_root.mkdir(parents=True, exist_ok=True)
    (soren_root / ".env").write_text(content, encoding="utf-8")


class TestResolveSorenRoot(unittest.TestCase):
    def test_override_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _make_global(Path(tmp))
            p = Path(tmp) / "override"
            p.mkdir()
            self.assertEqual(webui._resolve_soren_root(g, str(p)), p.resolve())

    def test_config_relative_to_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            g = _make_global(repo_root)
            g.webui.soren_root = "games/soviet_now"
            self.assertEqual(
                webui._resolve_soren_root(g, None),
                (repo_root / "games/soviet_now").resolve(),
            )

    def test_auto_discover(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            (repo_root / "games/soviet_now").mkdir(parents=True)
            (repo_root / "games/soviet_now" / "eloop_lib.sh").write_text("# x\n")
            g = _make_global(repo_root)
            self.assertEqual(
                webui._resolve_soren_root(g, None),
                (repo_root / "games/soviet_now").resolve(),
            )


class TestBroadcastPreviewTemplate(unittest.TestCase):
    def test_canonical_docich_template_wins_over_legacy_runtime_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            soren_root = Path(tmp) / "runtime"
            (soren_root / "overlays").mkdir(parents=True)
            (soren_root / "overlays/direct_broadcast_overlay.html").write_text(
                "legacy copy", encoding="utf-8"
            )
            handler = object.__new__(webui._Handler)
            handler.soren_root = soren_root
            sent = []
            handler._send_json = lambda status, payload: sent.append((status, payload))

            status = handler._handle_get_preview("broadcast", "full")

            repo_root = Path(webui.__file__).resolve().parents[2]
            canonical = repo_root / "overlays/direct_broadcast_overlay.html"
            self.assertEqual(status, 200)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][0], 200)
            self.assertEqual(sent[0][1]["path"], str(canonical))
            self.assertNotEqual(sent[0][1]["html"], "legacy copy")
            self.assertGreater(sent[0][1]["mtime"], 0)


class TestReadDotenv(unittest.TestCase):
    def test_parses_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_env(root, 'A=1\nB="quoted"\nC=with # comment\n# comment\n\n')
            d = webui._read_dotenv_dict(root)
            self.assertEqual(d["A"], "1")
            self.assertEqual(d["B"], "quoted")
            self.assertEqual(d["C"], "with")

    def test_invalid_keys_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_env(root, "1BAD=1\n=noval\nBAD_KEY\nGOOD=1\n")
            d = webui._read_dotenv_dict(root)
            self.assertEqual(d, {"GOOD": "1"})

    def test_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(webui._read_dotenv_dict(Path(tmp)), {})


class TestEffectiveValue(unittest.TestCase):
    def test_inheritance(self):
        d = {"AI_COMMON_AGENTS": "codex:a,codex:b"}
        self.assertEqual(webui._effective_value("RADIO_AGENTS", d), "codex:a,codex:b")
        self.assertEqual(webui._effective_value("RADIO_PREPASS_AGENTS", d), "codex:a,codex:b")
        self.assertEqual(webui._effective_value("COMMENT_AGENTS", d), "codex:a,codex:b")
        # COMMENT_TRANSLATION_AGENTS inherits COMMENT_AGENTS
        self.assertEqual(webui._effective_value("COMMENT_TRANSLATION_AGENTS", d), "codex:a,codex:b")

    def test_explicit_empty_falls_back(self):
        d = {"AI_COMMON_AGENTS": "codex:a", "RADIO_AGENTS": ""}
        self.assertEqual(webui._effective_value("RADIO_AGENTS", d), "codex:a")

    def test_defaults(self):
        self.assertEqual(
            webui._effective_value("AI_COMMON_AGENTS", {}).split(",")[:3],
            ["amd:DeepSeek-V4.1-Flash", "opencode-go:beam-contributor",
             "opencode-go:muse-ember-1.1"],
        )
        self.assertEqual(webui._effective_value("AI_AGENT_BACKOFF_SEC", {}), "600")


class TestValidateValue(unittest.TestCase):
    def test_valid_chain(self):
        webui._validate_value("AI_COMMON_AGENTS", "codex:a,codex:b,local")
        webui._validate_value("RADIO_AGENTS", "")  # empty = inherit

    def test_invalid_chain(self):
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS", "")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS", "codex:a,,local")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS", "codex:a;local")

    def test_backoff_items(self):
        webui._validate_value("AI_BACKOFF_SEC_ITEMS", "deepseek-v4-flash-free:86400 local:1800")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_BACKOFF_SEC_ITEMS", "deepseek-v4-flash-free")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_BACKOFF_SEC_ITEMS", "model:30")  # < 60

    def test_agent_backoff_sec(self):
        webui._validate_value("AI_AGENT_BACKOFF_SEC", "600")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_AGENT_BACKOFF_SEC", "abc")

    def test_failure_backoff_sec(self):
        # PR #125: 一過性障害用の短バックオフ (既定 300)
        webui._validate_value("AI_BACKOFF_FAILURE_SEC", "300")
        self.assertEqual(webui.DEFAULTS["AI_BACKOFF_FAILURE_SEC"], "300")
        self.assertIn("AI_BACKOFF_FAILURE_SEC", webui.WEBUI_ALLOWLIST)
        with self.assertRaises(ValueError):
            webui._validate_value("AI_BACKOFF_FAILURE_SEC", "abc")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_BACKOFF_FAILURE_SEC", "5")  # 30未満は拒否
        with self.assertRaises(ValueError):
            webui._validate_value("AI_BACKOFF_FAILURE_SEC", "-10")

    def test_peak_windows(self):
        webui._validate_value("PEAK_HOURS_WINDOWS", "10-13,15-19")
        webui._validate_value("PEAK_HOURS_WINDOWS", "22-02")
        webui._validate_value("PEAK_HOURS_WINDOWS", "")  # empty = disabled
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_WINDOWS", "10-25")

    def test_peak_bools(self):
        webui._validate_value("PEAK_HOURS_AGENT_SWAP_ENABLED", "0")
        webui._validate_value("PEAK_HOURS_AGENT_SWAP_ENABLED", "1")
        # ランタイム (core/helpers.sh) は "1" のみ有効と判定するため 0/1 限定
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_AGENT_SWAP_ENABLED", "true")
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_AGENT_SWAP_ENABLED", "2")

    def test_tz_rejects_shell_metachars(self):
        # .env は worker が bash で source するため、シェル構文は一切許さない
        webui._validate_value("PEAK_HOURS_TZ", "Asia/Tokyo")
        webui._validate_value("PEAK_HOURS_TZ", "UTC")
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_TZ", "$(touch /tmp/pwned)")
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_TZ", "Asia/Tokyo;rm -rf /")
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_TZ", "")
        with self.assertRaises(ValueError):
            webui._validate_value("PEAK_HOURS_TZ", "`id`")

    def test_non_string_rejected(self):
        with self.assertRaises(ValueError):
            webui._validate_value("AI_AGENT_BACKOFF_SEC", {"x": 1})

    def test_unknown_key(self):
        with self.assertRaises(ValueError):
            webui._validate_value("STREAM_KEY", "x" * 30)

    def test_stream_settings_validators(self):
        # allowlist/defaults 登録
        for k in (
            "SOREN_DIRECT_STREAM_SIZE",
            "SOREN_DIRECT_STREAM_FPS",
            "SOREN_DIRECT_STREAM_VIDEO_KBPS",
            "SOREN_DIRECT_STREAM_AUDIO_KBPS",
            "SOREN_DIRECT_STREAM_AUDIO_DELAY_MS",
            "DOCICH_CC_ENABLED",
        ):
            self.assertIn(k, webui.WEBUI_ALLOWLIST)
            self.assertIn(k, webui.DEFAULTS)
        # size
        webui._validate_value("SOREN_DIRECT_STREAM_SIZE", "1280x720")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_SIZE", "1280")  # 形式不正
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_SIZE", "100x720")  # 幅 < 320
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_SIZE", "4096x2160")  # 幅 > 3840
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_SIZE", "1281x720")  # 奇数
        # int range (lib/direct_stream.py load_config と同じ範囲)
        webui._validate_value("SOREN_DIRECT_STREAM_FPS", "30")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_FPS", "0")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_FPS", "61")
        webui._validate_value("SOREN_DIRECT_STREAM_VIDEO_KBPS", "4500")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_VIDEO_KBPS", "499")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_VIDEO_KBPS", "6001")
        webui._validate_value("SOREN_DIRECT_STREAM_AUDIO_KBPS", "160")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_AUDIO_KBPS", "63")
        webui._validate_value("SOREN_DIRECT_STREAM_AUDIO_DELAY_MS", "150")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_AUDIO_DELAY_MS", "-1")
        with self.assertRaises(ValueError):
            webui._validate_value("SOREN_DIRECT_STREAM_FPS", "abc")
        # cc bool
        webui._validate_value("DOCICH_CC_ENABLED", "0")
        webui._validate_value("DOCICH_CC_ENABLED", "1")
        for bad in ("true", "2", "", "yes"):
            with self.assertRaises(ValueError):
                webui._validate_value("DOCICH_CC_ENABLED", bad)

    def test_chain_pause_values(self):
        # <CHAIN>_PAUSED = "index:agent" (空 = 停止なし)。全チェーン分を allowlist に持つ。
        for key in webui.CHAIN_KEYS:
            pause_key = webui.CHAIN_PAUSE_KEYS[key]
            self.assertIn(pause_key, webui.WEBUI_ALLOWLIST)
            self.assertIn(pause_key, webui.DEFAULTS)
            self.assertEqual(webui.CHAIN_PAUSE_KEY_TO_CHAIN[pause_key], key)
            webui._validate_value(pause_key, "")
            webui._validate_value(pause_key, "0:codex:a,3:vercel:poolside/laguna-s-2.1-free")
        webui._validate_value("AI_COMMON_AGENTS_PAUSED", "12:local")
        # 同一 agent の複数エントリはチェーン内重複の位置記録として有効
        webui._validate_value("AI_COMMON_AGENTS_PAUSED", "0:codex:a,2:codex:a")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS_PAUSED", "codex:a")  # index なし
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS_PAUSED", "1000:codex:a")  # index 過大
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS_PAUSED", "0:codex:a;rm -rf /")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS_PAUSED", "0:$(touch /tmp/pwned)")
        with self.assertRaises(ValueError):
            webui._validate_value("AI_COMMON_AGENTS_PAUSED", ",".join(f"{i}:codex:a{i}" for i in range(65)))


class TestStreamControl(unittest.TestCase):
    def _soren(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        soren = Path(tmp.name) / "soren"
        (soren / "tmp/state").mkdir(parents=True)
        return soren

    def _write_status(self, soren: Path, payload: dict):
        d = soren / "tmp/state/direct_stream"
        d.mkdir(parents=True, exist_ok=True)
        (d / "status.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_state_off_without_status_file(self):
        soren = self._soren()
        st = webui._get_stream_status(soren)
        self.assertEqual(st["state"], "off")
        self.assertFalse(st["paused"])
        self.assertFalse(st["running"])

    def test_state_live_with_alive_pid(self):
        soren = self._soren()
        self._write_status(
            soren,
            {"running": True, "pid": os.getpid(), "ffmpeg_pid": os.getpid(), "backend": "ffmpeg", "fps": 30.0},
        )
        st = webui._get_stream_status(soren)
        self.assertEqual(st["state"], "live")
        self.assertTrue(st["runner_alive"])
        self.assertTrue(st["ffmpeg_alive"])

    def test_state_off_with_dead_pid(self):
        soren = self._soren()
        self._write_status(soren, {"running": True, "pid": 3999999, "ffmpeg_pid": 3999998})
        st = webui._get_stream_status(soren)
        self.assertEqual(st["state"], "off")

    def test_state_paused_marker_wins_over_stale_status(self):
        soren = self._soren()
        self._write_status(soren, {"running": False, "pid": None, "ffmpeg_pid": None})
        webui._set_worker_paused(soren, "direct_stream", True)
        st = webui._get_stream_status(soren)
        self.assertEqual(st["state"], "paused")
        self.assertTrue(st["paused"])
        webui._set_worker_paused(soren, "direct_stream", False)
        self.assertFalse(webui._is_worker_paused(soren, "direct_stream"))

    def test_pause_marker_content_and_unsupported_worker(self):
        soren = self._soren()
        webui._set_worker_paused(soren, "chat_worker", True)
        marker = soren / "tmp/state/chat_worker.paused"
        self.assertTrue(marker.is_file())
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertTrue(data["paused"])
        self.assertEqual(data["source"], "webui")
        with self.assertRaises(ValueError):
            webui._set_worker_paused(soren, "radio_worker", True)

    def test_chat_flag_in_stream_status(self):
        soren = self._soren()
        self.assertFalse(webui._get_stream_status(soren)["chat_paused"])
        webui._set_worker_paused(soren, "chat_worker", True)
        self.assertTrue(webui._get_stream_status(soren)["chat_paused"])

    def test_stop_is_noop_when_no_processes(self):
        soren = self._soren()
        # スクリプトが無い環境ではフォールバック経路になり、プロセスが無いため即完了
        result = webui._stop_stream_runner(soren)
        self.assertTrue(result["stopped"])
        self.assertEqual(result["method"], "signal_fallback")
        self.assertFalse(result["escalated_kill"])
        self.assertEqual(result["remaining_pids"], [])
        self.assertTrue(webui._is_worker_paused(soren, "direct_stream"))

    def test_stop_prefers_direct_stream_stop_script(self):
        soren = self._soren()
        calls = []

        def fake_script(root):
            calls.append(root)
            return {"ok": True, "rc": 0, "detail": ""}

        original = webui._run_direct_stream_stop_script
        webui._run_direct_stream_stop_script = fake_script
        try:
            result = webui._stop_stream_runner(soren)
        finally:
            webui._run_direct_stream_stop_script = original
        self.assertEqual(calls, [soren])
        self.assertTrue(result["stopped"])
        self.assertEqual(result["method"], "direct_stream_stop")
        self.assertFalse(result["escalated_kill"])
        self.assertTrue(webui._is_worker_paused(soren, "direct_stream"))

    def test_stop_falls_back_to_signals_when_script_fails(self):
        import subprocess as _subprocess

        soren = self._soren()
        original_script = webui._run_direct_stream_stop_script
        original_pids = webui._stream_runner_pids
        sleeper = _subprocess.Popen(["sleep", "30"])

        def fake_pids(root):
            # 子プロセスのゾンビ化 (未 wait) は OS 由来のノイズなので、
            # 生存判定だけをスタブしてシグナル送信ロジックを検証する
            return [sleeper.pid] if sleeper.poll() is None else []

        try:
            webui._run_direct_stream_stop_script = lambda root: {"ok": False, "detail": "stub failure"}
            webui._stream_runner_pids = fake_pids
            result = webui._stop_stream_runner(soren)
            self.assertEqual(result["method"], "signal_fallback")
            self.assertTrue(result["stopped"])
            self.assertFalse(result["escalated_kill"])
            self.assertEqual(result["remaining_pids"], [])
        finally:
            webui._run_direct_stream_stop_script = original_script
            webui._stream_runner_pids = original_pids
            if sleeper.poll() is None:
                sleeper.kill()
                sleeper.wait(timeout=5)

    def test_stop_script_helper_missing_script(self):
        soren = self._soren()
        result = webui._run_direct_stream_stop_script(soren)
        self.assertFalse(result["ok"])
        self.assertIn("missing", result["detail"])


class TestDotenvQuote(unittest.TestCase):
    def test_plain_value_unquoted(self):
        self.assertEqual(webui._dotenv_quote("codex:a,codex:b"), "codex:a,codex:b")
        self.assertEqual(webui._dotenv_quote("600"), "600")

    def test_space_value_quoted(self):
        self.assertEqual(
            webui._dotenv_quote("deepseek-v4-flash-free:86400 local:1800"),
            '"deepseek-v4-flash-free:86400 local:1800"',
        )

    def test_shell_metachars_escaped(self):
        self.assertEqual(webui._dotenv_quote('a"b$c`d'), r'"a\"b\$c\`d"')


class TestSanitize(unittest.TestCase):
    def test_sanitize_agent(self):
        self.assertEqual(webui._sanitize_agent("codex:deepseek-v4-flash-free"), "codex_deepseek-v4-flash-free")
        self.assertEqual(webui._sanitize_agent("codex:amd-token-factory/deepseek"), "codex_amd-token-factory_deepseek")
        self.assertEqual(webui._sanitize_agent(""), "")

    def test_fmt_remaining(self):
        self.assertEqual(webui._fmt_remaining(3600), "1h")
        self.assertEqual(webui._fmt_remaining(3660), "1h01m")
        self.assertEqual(webui._fmt_remaining(120), "2m")
        self.assertEqual(webui._fmt_remaining(45), "45s")

    def test_peak_time_validity(self):
        self.assertTrue(webui._is_valid_peak_time("10"))
        self.assertTrue(webui._is_valid_peak_time("1330"))
        self.assertTrue(webui._is_valid_peak_time("13:30"))
        self.assertFalse(webui._is_valid_peak_time("24"))
        self.assertFalse(webui._is_valid_peak_time("13:99"))


class TestAtomicEnvUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "tmp/state").mkdir(parents=True)
        _write_env(self.root, "AI_AGENT_BACKOFF_SEC=600\nMODEL_IMPROVE_LIST=codex:a\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_updates_and_preserves(self):
        mtime = webui._dotenv_mtime(self.root)
        new_mtime = webui._atomic_env_update(self.root, {"AI_AGENT_BACKOFF_SEC": "900", "RADIO_AGENTS": "codex:b"}, mtime)
        self.assertIsInstance(new_mtime, int)
        d = webui._read_dotenv_dict(self.root)
        self.assertEqual(d["AI_AGENT_BACKOFF_SEC"], "900")
        self.assertEqual(d["RADIO_AGENTS"], "codex:b")
        self.assertEqual(d["MODEL_IMPROVE_LIST"], "codex:a")

    def test_empty_value_removes_override(self):
        _write_env(self.root, "RADIO_AGENTS=codex:x\n")
        webui._atomic_env_update(self.root, {"RADIO_AGENTS": ""}, None)
        d = webui._read_dotenv_dict(self.root)
        self.assertNotIn("RADIO_AGENTS", d)

    def test_mtime_mismatch_raises(self):
        with self.assertRaises(ValueError):
            webui._atomic_env_update(self.root, {"AI_AGENT_BACKOFF_SEC": "900"}, 12345)

    def test_creates_file_when_missing(self):
        root2 = Path(self.tmp.name) / "sub"
        root2.mkdir()
        (root2 / "tmp/state").mkdir(parents=True)
        webui._atomic_env_update(root2, {"AI_COMMON_AGENTS": "codex:a"}, None)
        env = root2 / ".env"
        self.assertTrue(env.is_file())
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        self.assertEqual(webui._read_dotenv_dict(root2)["AI_COMMON_AGENTS"], "codex:a")

    def test_backup_created(self):
        webui._atomic_env_update(self.root, {"AI_AGENT_BACKOFF_SEC": "900"}, None)
        backups = list(self.root.glob(".env.bak.*"))
        self.assertEqual(len(backups), 1)

    def test_space_value_quoted_in_file(self):
        webui._atomic_env_update(self.root, {"AI_BACKOFF_SEC_ITEMS": "deepseek-v4-flash-free:86400 local:1800"}, None)
        lines = (self.root / ".env").read_text(encoding="utf-8").splitlines()
        self.assertIn('AI_BACKOFF_SEC_ITEMS="deepseek-v4-flash-free:86400 local:1800"', lines)

    def test_chain_pause_key_written_and_removed(self):
        webui._atomic_env_update(self.root, {"AI_COMMON_AGENTS_PAUSED": "1:codex:b"}, None)
        self.assertEqual(webui._read_dotenv_dict(self.root)["AI_COMMON_AGENTS_PAUSED"], "1:codex:b")
        # 空 = 停止なし → 行を削除 (継承キーと同じ扱い)
        webui._atomic_env_update(self.root, {"AI_COMMON_AGENTS_PAUSED": ""}, None)
        self.assertNotIn("AI_COMMON_AGENTS_PAUSED", webui._read_dotenv_dict(self.root))

    def test_peak_windows_empty_line_preserved(self):
        webui._atomic_env_update(self.root, {"PEAK_HOURS_WINDOWS": ""}, None)
        env = self.root / ".env"
        self.assertIn("PEAK_HOURS_WINDOWS=", env.read_text(encoding="utf-8").splitlines())
        # 空=無効として有効値は空になる
        self.assertEqual(webui._effective_value("PEAK_HOURS_WINDOWS", webui._read_dotenv_dict(self.root)), "")

    def test_key_not_in_allowlist_rejected(self):
        with self.assertRaises(ValueError):
            webui._atomic_env_update(self.root, {"STREAM_KEY": "x"}, None)


class TestBackoffDir(unittest.TestCase):
    def test_default_under_soren_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(webui._backoff_dir(root), root / "tmp/state/ai_backoff")
            self.assertEqual(webui._stats_dir(root), root / "tmp/state/ai_stats")


class TestOverlayEventMutationLock(unittest.TestCase):
    def test_post_overlay_event_uses_shared_atomic_append(self):
        class FakeHandler:
            soren_root = Path("/tmp/fake-soren")
            def __init__(self):
                self.sent = []
            def _read_body(self):
                return json.dumps({
                    "category": "worker", "title": "manual", "body": "x", "level": "info"
                }).encode("utf-8"), None
            def _send_error_json(self, *args):
                self.sent.append(("error", args))
            def _send_json(self, status, payload):
                self.sent.append((status, payload))

        fake = FakeHandler()
        event = {"ts": 123, "category": "worker", "title": "manual", "body": "x", "level": "info"}
        with mock.patch("docich.webui.shared_overlay_queue.append_event", return_value=True) as append, \
             mock.patch("docich.webui._load_overlay_events", return_value=[event]), \
             mock.patch("docich.webui._regenerate_event_overlay", return_value=True):
            rc = webui._Handler._handle_post_overlay_event(fake)
        self.assertEqual(rc, 200)
        append.assert_called_once()
        args, kwargs = append.call_args
        self.assertEqual(args[0], fake.soren_root)
        self.assertEqual(args[1]["title"], "manual")
        self.assertFalse(kwargs["strict"])
        self.assertFalse(kwargs["regenerate"])


class TestAudioQueue(unittest.TestCase):
    def test_comment_queue_dir_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(webui._comment_queue_dir(root), root / "tmp/.comment_queue")

    def test_comment_queue_dir_from_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_env(root, 'COMMENT_QUEUE_DIR="tmp/custom_queue"\n')
            self.assertEqual(webui._comment_queue_dir(root), root / "tmp/custom_queue")

    def test_enqueue_audio_text_creates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            res = webui._enqueue_audio_text(root, "お待たせしております。", "webui_test")
            self.assertTrue(res["ok"])
            self.assertFalse(res["dedup"])
            self.assertIsNotNone(res["filename"])
            f = root / "tmp/.comment_queue" / res["filename"]
            self.assertTrue(f.is_file())
            self.assertEqual(f.read_text(encoding="utf-8").strip(), "お待たせしております。")


    def test_enqueue_failure_releases_dedup_claim_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            with mock.patch("docich.webui.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    webui._enqueue_audio_text(root, "再試行する通知", "webui_test")
            retried = webui._enqueue_audio_text(root, "再試行する通知", "webui_test")
            self.assertFalse(retried["dedup"])
            self.assertIsNotNone(retried["filename"])

    def test_audio_delivery_key_is_durable_and_event_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {"COMMENT_AUDIO_DEDUP_TTL_SEC": "0"}):
                first = webui._enqueue_audio_text(
                    root, "同じペーパー通知", "crypto_paper", delivery_key="fill:event-a"
                )
                self.assertFalse(first["dedup"])
                if first.get("path"):
                    Path(first["path"]).unlink(missing_ok=True)
                replay = webui._enqueue_audio_text(
                    root, "同じペーパー通知", "crypto_paper", delivery_key="fill:event-a"
                )
                other = webui._enqueue_audio_text(
                    root, "同じペーパー通知", "crypto_paper", delivery_key="fill:event-b"
                )
            self.assertTrue(replay["dedup"])
            self.assertFalse(other["dedup"])

    def test_audio_delivery_key_claim_is_released_on_enqueue_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch("docich.webui.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    webui._enqueue_audio_text(
                        root, "再試行するペーパー通知", "crypto_paper", delivery_key="fill:retry"
                    )
            retried = webui._enqueue_audio_text(
                root, "再試行するペーパー通知", "crypto_paper", delivery_key="fill:retry"
            )
            self.assertFalse(retried["dedup"])

    def test_audio_delivery_recovers_after_prepared_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_replace = os.replace
            def crash_before_publish(src, dst):
                if Path(dst).name.startswith("comment_announce_") and Path(dst).suffix == ".txt":
                    raise SystemExit("process died before publish")
                return real_replace(src, dst)
            with mock.patch("docich.webui.os.replace", side_effect=crash_before_publish):
                with self.assertRaises(SystemExit):
                    webui._enqueue_audio_text(
                        root, "PAPER 模擬通知", "crypto_paper", delivery_key="crash:prepared",
                        generation_model="amd-api:DeepSeek-V4.1-Flash")
            queue = root / "tmp/.comment_queue"
            self.assertEqual(list(queue.glob("comment_announce_*.txt")), [])
            with mock.patch("docich.webui.time.time", return_value=time.time() + 1000):
                result = webui._enqueue_audio_text(root, "PAPER 模擬通知", "crypto_paper", delivery_key="crash:prepared")
            self.assertFalse(result["dedup"])
            audio = list(queue.glob("comment_announce_*.txt"))
            self.assertEqual(len(audio), 1)
            meta = json.loads(Path(str(audio[0])[:-len(".txt")] + ".meta.json").read_text(encoding="utf-8"))
            # The first crashed attempt persisted the model in the receipt; the
            # retry need not know it again for the same durable event.
            self.assertEqual(meta, {"model": "amd-api:DeepSeek-V4.1-Flash", "corner": "crypto_paper"})

    def test_audio_delivery_publish_crash_remains_dedup_after_consumption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_replace = os.replace
            def crash_after_publish(src, dst):
                result = real_replace(src, dst)
                if Path(dst).name.startswith("comment_announce_") and Path(dst).suffix == ".txt":
                    Path(dst).unlink()  # consumer can finish before producer ACK
                    raise SystemExit("process died after publish")
                return result
            with mock.patch("docich.webui.os.replace", side_effect=crash_after_publish):
                with self.assertRaises(SystemExit):
                    webui._enqueue_audio_text(root, "PAPER 模擬通知", "crypto_paper", delivery_key="crash:published")
            with mock.patch("docich.webui.time.time", return_value=time.time() + 1000):
                result = webui._enqueue_audio_text(root, "PAPER 模擬通知", "crypto_paper", delivery_key="crash:published")
            self.assertTrue(result["dedup"])
            self.assertEqual(list((root / "tmp/.comment_queue").glob("comment_announce_*.txt")), [])

    def test_enqueue_audio_text_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            r1 = webui._enqueue_audio_text(root, "同じテキストです", "webui_test")
            self.assertFalse(r1["dedup"])
            r2 = webui._enqueue_audio_text(root, "同じテキストです", "webui_test")
            self.assertTrue(r2["dedup"])
            self.assertIsNone(r2["filename"])

    def test_enqueue_speaker_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            res = webui._enqueue_audio_text(root, "話者テスト", "webui_test", speaker="46")
            side = Path(str(root / "tmp/.comment_queue" / res["filename"]) + ".speaker")
            self.assertTrue(side.is_file())
            self.assertEqual(side.read_text(encoding="utf-8"), "46")

    def test_enqueue_generation_model_sidecar_without_delivery_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            res = webui._enqueue_audio_text(
                root, "生成metadataテスト", "webui_test",
                generation_model="amd-api:DeepSeek-V4.1-Flash")
            audio = root / "tmp/.comment_queue" / res["filename"]
            meta = json.loads(Path(str(audio)[:-len(".txt")] + ".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta, {"model": "amd-api:DeepSeek-V4.1-Flash", "corner": "webui_test"})

    def test_enqueue_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(root, "", "webui_test")
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(root, "a" * 1001, "webui_test")
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(root, "ok", "bad source!")
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(root, "ok", "webui_test", speaker="bad speaker!")
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(
                    root, "ok", "crypto_paper", delivery_key="fill:event",
                    generation_model="bad model with spaces")
            with self.assertRaises(ValueError):
                webui._enqueue_audio_text(
                    root, "ok", "crypto_paper", delivery_key="fill:event",
                    generation_model="/bad-prefix")

    def test_list_audio_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            webui._enqueue_audio_text(root, "一件目", "webui_test")
            webui._enqueue_audio_text(root, "二件目", "webui_test", speaker="109")
            items = webui._list_audio_queue(root)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]["preview"], "一件目")
            self.assertEqual(items[1]["preview"], "二件目")
            self.assertEqual(items[1]["speaker"], "109")

    def test_audio_hash(self):
        self.assertEqual(len(webui._comment_audio_hash("abc")), 32)


class TestPredictions(unittest.TestCase):
    def test_clean_remote_prediction_drops_unknown_fields(self):
        item = webui._prediction_clean_remote_item(
            {
                "id": "prediction-1",
                "title": "12ゲーム中に建国できる？",
                "status": "ACTIVE",
                "outcomes": [{"id": "outcome-1", "title": "建国なし", "users": 2, "secret": "drop"}],
                "secret_token": "must-not-escape",
            }
        )
        self.assertEqual(item["id"], "prediction-1")
        self.assertNotIn("secret_token", item)
        self.assertNotIn("secret", item["outcomes"][0])

    def test_status_snapshot_is_safe_when_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            (root / "eloop_lib.sh").write_text("# x\n")
            status = webui._prediction_status_snapshot(root)
            self.assertIn("enabled", status)
            self.assertNotIn("TWITCH_PREDICTIONS_TOKEN", json.dumps(status))

    def test_action_argument_validation(self):
        # The allowlisted action vocabulary is intentionally small; this also
        # guards against accidentally turning the shell wrapper into a command
        # injection surface.
        self.assertEqual(webui.PREDICTION_ACTIONS, {"create", "resolve", "cancel", "sync"})
        self.assertEqual(len(webui.PREDICTION_OUTCOME_LABELS), 4)


class TestRunWebuiDryRun(unittest.TestCase):
    def test_dry_run_returns_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            g = _make_global(repo_root)
            rc = webui.run_webui(g, soren_root=str(repo_root), dry_run=True)
            self.assertEqual(rc, 0)


class TestRunWebuiStartsWithoutSorenRoot(unittest.TestCase):
    """issue #43 受入条件1: soviet_now未配置でもWebUIが起動すること。

    実ソケットは張るが listen ループには入らせず (serve_forever を no-op 化)、
    `run_webui` が soren_root 不在を理由に起動前 return しないことだけを確認する。
    """

    def test_run_webui_starts_when_soren_root_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            g = _make_global(repo_root)
            missing = repo_root / "no_such_soren_root"
            self.assertFalse(missing.exists())
            orig_cls = webui.ThreadingHTTPServer

            class _NoServeServer(orig_cls):
                def serve_forever(self, poll_interval=0.5):
                    return

                def shutdown(self):
                    return

            out = io.StringIO()
            with mock.patch.object(webui, "ThreadingHTTPServer", _NoServeServer):
                with contextlib.redirect_stdout(out):
                    rc = webui.run_webui(g, bind="127.0.0.1", port=0, soren_root=str(missing))
            self.assertEqual(rc, 0)
            self.assertIn("soviet_now 未配置として起動します", out.getvalue())


class TestHttpHandlers(unittest.TestCase):
    """実サーバー (ThreadingHTTPServer) を起動して API を叩く。"""

    # issue #42: /api/workers (POST), /api/stream (POST), /api/config (PUT) は
    # dangerous action として confirm:true を要求する。_request() は明示指定が
    # 無ければ自動で付与し、既存の大量の呼び出し箇所を書き換えずに済むようにする。
    _CONFIRM_PATHS = {("POST", "/api/workers"), ("POST", "/api/stream"), ("PUT", "/api/config")}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo_root = Path(self.tmp.name)
        self.soren = self.repo_root / "soren"
        (self.soren / "tmp/state").mkdir(parents=True)
        (self.soren / "eloop_lib.sh").write_text("# x\n")
        _write_env(self.soren, "AI_AGENT_BACKOFF_SEC=600\n")
        self.g = _make_global(self.repo_root)
        self.server = _tracking_server_class()(("127.0.0.1", 0), webui._Handler)
        webui._Handler.g = self.g
        webui._Handler.soren_root = self.soren
        webui._Handler.read_only = False
        webui._Handler.start_time = time.time()
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        import http.client

        self.client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        # issue #42: mutation には CSRF token が必要。setUp 時点 (token 未設定) に
        # 一度取得しておけば、CSRF secret は bearer token と無関係なので後段で
        # self.g.webui.token を変更するテストでも有効なまま使える。
        self.csrf_token = self._fetch_csrf()

    def tearDown(self):
        self.client.close()
        # ThreadingHTTPServer serves each request in its own daemon thread and
        # shutdown() only stops the accept loop.  ThreadingMixIn._Threads does
        # not track daemon threads, so server_close() does not join a handler
        # that is still finishing (for example writing the mutation audit
        # event); that writer would race the temp-dir removal and fail it with
        # ``OSError [Errno 39] Directory not empty``.  Wait for the tracked
        # handlers explicitly before cleanup.
        stuck = _shutdown_test_server(self.server, self.thread)
        _assert_no_stuck_handlers(self, stuck)
        self.tmp.cleanup()

    def _fetch_csrf(self):
        self.client.request("GET", "/api/csrf")
        res = self.client.getresponse()
        data = json.loads(res.read().decode("utf-8"))
        return data["csrf_token"]

    def _request(self, method, path, body=None, headers=None):
        import json as _json

        hdrs = dict(headers or {})
        if method in ("POST", "PUT", "DELETE"):
            hdrs.setdefault("X-CSRF-Token", self.csrf_token)
        if isinstance(body, dict) and (method, path) in self._CONFIRM_PATHS and "confirm" not in body:
            body = dict(body)
            body["confirm"] = True
        if body is not None and not isinstance(body, bytes):
            body = _json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        self.client.request(method, path, body=body, headers=hdrs)
        res = self.client.getresponse()
        return res.status, json.loads(res.read().decode("utf-8"))

    def test_get_health(self):
        status, data = self._request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

    def test_get_index(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        self.assertIn("docich webui", body)

    def test_put_config_roundtrip(self):
        status, data = self._request("GET", "/api/config")
        mtime = data["env_mtime"]
        status, data = self._request("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}, "expected_mtime": mtime})
        self.assertEqual(status, 200, data)
        status, data = self._request("GET", "/api/config")
        entry = next(e for e in data["entries"] if e["key"] == "AI_AGENT_BACKOFF_SEC")
        self.assertEqual(entry["value"], "900")
        self.assertTrue(entry["in_env"])

    def test_chain_pause_roundtrip(self):
        status, data = self._request("GET", "/api/config")
        self.assertEqual(status, 200)
        mtime = data["env_mtime"]
        status, data = self._request(
            "PUT", "/api/config",
            {"values": {
                "AI_COMMON_AGENTS": "codex:a",
                "AI_COMMON_AGENTS_PAUSED": "1:codex:b",
            }, "expected_mtime": mtime},
        )
        self.assertEqual(status, 200, data)
        status, data = self._request("GET", "/api/config")
        self.assertEqual(status, 200)
        entries = {e["key"]: e for e in data["entries"]}
        # 停止中モデルは本体チェーンから除外され、位置は *_PAUSED に残る
        self.assertEqual(entries["AI_COMMON_AGENTS"]["value"], "codex:a")
        self.assertEqual(entries["AI_COMMON_AGENTS_PAUSED"]["value"], "1:codex:b")
        self.assertTrue(entries["AI_COMMON_AGENTS_PAUSED"]["in_env"])

    def test_chain_pause_validation_rejects_malformed(self):
        status, data = self._request(
            "PUT", "/api/config",
            {"values": {"AI_COMMON_AGENTS_PAUSED": "codex:b"}},
        )
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "validation_error")
        self.assertEqual(data["field"], "AI_COMMON_AGENTS_PAUSED")

    def test_chain_pause_requires_confirm(self):
        # confirm なしは 428 (他の dangerous action と同じ)
        status, data = self._request(
            "PUT", "/api/config",
            {"values": {"AI_COMMON_AGENTS_PAUSED": "0:codex:b"}, "confirm": False},
        )
        self.assertEqual(status, 428)
        self.assertEqual(data["error"], "confirmation_required")

    def test_twitch_ads_toggle_roundtrip(self):
        status, data = self._request("GET", "/api/config")
        self.assertEqual(status, 200)
        entry = next(e for e in data["entries"] if e["key"] == "TWITCH_ADS_ENABLED")
        self.assertEqual(entry["effective"], "1")
        mtime = data["env_mtime"]
        status, data = self._request(
            "PUT", "/api/config",
            {"values": {"TWITCH_ADS_ENABLED": "0"}, "expected_mtime": mtime},
        )
        self.assertEqual(status, 200, data)
        status, data = self._request("GET", "/api/config")
        entry = next(e for e in data["entries"] if e["key"] == "TWITCH_ADS_ENABLED")
        self.assertEqual(entry["value"], "0")
        self.assertEqual(entry["effective"], "0")

    def test_twitch_ads_toggle_rejects_non_boolean(self):
        status, data = self._request(
            "PUT", "/api/config", {"values": {"TWITCH_ADS_ENABLED": "yes"}}
        )
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "validation_error")

    def test_index_contains_twitch_ads_toggle(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        self.assertIn('id="twitch-ads-enabled"', body)
        self.assertIn('id="twitch-ads-save"', body)

    def test_index_contains_chain_pause_controls(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        self.assertIn("data-pause=", body)
        self.assertIn("_PAUSED", body)
        self.assertIn("parsePausedEntries", body)

    def test_index_hides_predictions_tab_when_worker_stopped(self):
        # 予想ワーカーが止まっているときに Predictions タブを隠すフロント処理が
        # index HTML に含まれ、dashboard の workers 応答から起動判定していること。
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        self.assertIn("applyPredictionsTabVisibility", body)
        self.assertIn('w.worker==="prediction_worker"', body)
        self.assertIn('predW.status==="ok"', body)

    def test_put_config_conflict(self):
        status, data = self._request("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}, "expected_mtime": 12345})
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], "conflict")

    def test_put_config_tz_injection_rejected(self):
        status, data = self._request("PUT", "/api/config", {"values": {"PEAK_HOURS_TZ": "$(touch /tmp/pwned)"}, "expected_mtime": 12345})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "validation_error")

    def test_put_config_unknown_key_rejected(self):
        status, data = self._request("PUT", "/api/config", {"values": {"STREAM_KEY": "x"}})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "not_allowed")

    def test_put_config_invalid_json(self):
        self.client.request("PUT", "/api/config", body=b"{invalid", headers={"Content-Type": "application/json", "X-CSRF-Token": self.csrf_token})
        res = self.client.getresponse()
        self.assertEqual(res.status, 400)

    def test_put_config_bad_content_length(self):
        self.client.request("PUT", "/api/config", body=b"{}", headers={"Content-Length": "abc", "X-CSRF-Token": self.csrf_token})
        res = self.client.getresponse()
        self.assertEqual(res.status, 400)
        res.read()

    def test_put_config_body_too_large(self):
        status, data = self._request("PUT", "/api/config", body="x" * (webui.MAX_BODY_BYTES + 1))
        self.assertEqual(status, 413)

    def test_early_403_with_unread_body_is_not_reset(self):
        # issue #2415: 本文を読まずに返す早期 403 で、本文送信中のクライアントが
        # RST (ConnectionResetError) を受けず応答を読めること。
        import socket as _socket
        # カーネル送信バッファを超えるが drain 上限 (_BODY_DRAIN_CAP_BYTES) 内の本文。
        # 未読のまま close すると、送信中の sendall() が RST で失敗する。
        body = b'{"values": {"PEAK_HOURS_TZ": "UTC", "PAD": "' + b"a" * (200 * 1024) + b'"}}'
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("PUT /api/config HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "Content-Length: " + str(len(body)) + "\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sock.sendall(body)
            sock.settimeout(2.0)
            buf = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
        finally:
            sock.close()
        self.assertIn(b"403", buf.split(b"\r\n", 1)[0])

    def test_early_404_with_unread_body_is_not_reset(self):
        # issue #2415: 未知パスの 404 も本文を読まずに close しない。
        import socket as _socket
        body = b'{"pad": "' + b"a" * (200 * 1024) + b'"}'
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("POST /api/does-not-exist HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "X-CSRF-Token: " + self.csrf_token + "\r\n"
                 "Content-Length: " + str(len(body)) + "\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sock.sendall(body)
            sock.settimeout(2.0)
            buf = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
        finally:
            sock.close()
        self.assertIn(b"404", buf.split(b"\r\n", 1)[0])

    def test_early_401_with_oversized_declared_length_is_bounded(self):
        # issue #2415: 早期エラー前の drain は上限超過の宣言長でも bounded に
        # 打ち切り、本文を送らないクライアントで handler を占有しない。
        import socket as _socket
        import time as _time
        self.g.webui.token = "supersecret123"
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("PUT /api/config HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "Content-Length: 1000000000\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sock.settimeout(2.0)
            t0 = _time.monotonic()
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if _time.monotonic() - t0 > 2.0:
                    break
            self.assertLess(_time.monotonic() - t0, 2.0, "401 が deadline 内に返らなかった")
            self.assertIn(b"401", buf.split(b"\r\n", 1)[0])
        finally:
            sock.close()
            self.g.webui.token = ""

    def _raw_get_with_body(self, path, body):
        # issue #2415 (do_GET): body を付けた GET を送り、応答の先頭行を返す。
        # 送信中に RST が来ると sendall/recv が ConnectionResetError で落ちる。
        import socket as _socket
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("GET " + path + " HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Length: " + str(len(body)) + "\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sock.sendall(body)
            sock.settimeout(2.0)
            buf = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
        finally:
            sock.close()
        return buf.split(b"\r\n", 1)[0]

    def test_get_unauthorized_with_unread_body_is_not_reset(self):
        self.g.webui.token = "supersecret123"
        try:
            status_line = self._raw_get_with_body("/api/health", b"x" * (200 * 1024))
        finally:
            self.g.webui.token = ""
        self.assertIn(b"401", status_line)

    def test_get_root_with_unread_body_is_drained(self):
        # RST の発生はタイミング依存で決定的に観測できないため、drain が宣言長で
        # 呼ばれたことを数える (issue #2415)。修正前は呼ばれず必ず落ちる。
        size = 200 * 1024
        original = webui._Handler._drain_oversized_body
        with mock.patch.object(webui._Handler, "_drain_oversized_body", autospec=True,
                               side_effect=original) as drain:
            status_line = self._raw_get_with_body("/", b"x" * size)
        self.assertIn(b"200", status_line)
        self.assertIn(mock.call(mock.ANY, size), drain.call_args_list)

    def test_beta_control_oversized_body_is_not_reset(self):
        # issue #2415 (_handle_beta_control): 長さ上限 (4096) を超える本文を読まずに
        # 400 で返すと、送信中のクライアントが RST を受けて応答を読めない。
        import socket as _socket
        body = b"x" * (200 * 1024)
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            with mock.patch.object(webui._Handler, "_identity", return_value="operator"):
                sock.sendall(
                    ("POST /api/tsuitate-beta HTTP/1.1\r\n"
                     "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                     "Content-Type: application/json\r\n"
                     "X-CSRF-Token: " + self.csrf_token + "\r\n"
                     "Content-Length: " + str(len(body)) + "\r\n"
                     "Connection: close\r\n\r\n").encode("ascii")
                )
                sock.sendall(body)
                sock.settimeout(2.0)
                buf = b""
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
        finally:
            sock.close()
        self.assertIn(b"400", buf.split(b"\r\n", 1)[0])

    def test_put_config_body_too_large_no_body_returns_413_within_deadline(self):
        # 生ソケットで巨大 Content-Length を宣言し本文を送らない。
        # drain に deadline が無いと 413 が返らずハングする (review P2)。
        import socket as _socket
        import time as _time
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("PUT /api/config HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "X-CSRF-Token: " + self.csrf_token + "\r\n"
                 "Content-Length: 1000000000\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sock.settimeout(2.0)
            t0 = _time.monotonic()
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if _time.monotonic() - t0 > 2.0:
                    break
            elapsed = _time.monotonic() - t0
            self.assertLess(elapsed, 2.0, "413 が deadline 内に返らなかった")
            self.assertIn(b"413", buf.split(b"\r\n", 1)[0])
        finally:
            sock.close()

    def test_put_config_body_too_large_partial_body_returns_413_within_deadline(self):
        # 本文を一部だけ送って停止するケースでも deadline 内に 413 を返す。
        import socket as _socket
        import time as _time
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(
                ("PUT /api/config HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "X-CSRF-Token: " + self.csrf_token + "\r\n"
                 "Content-Length: 262145\r\n"
                 "Connection: close\r\n\r\n" + "x" * 17).encode("ascii")
            )
            sock.settimeout(2.0)
            t0 = _time.monotonic()
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if _time.monotonic() - t0 > 2.0:
                    break
            elapsed = _time.monotonic() - t0
            self.assertLess(elapsed, 2.0, "413 が deadline 内に返らなかった")
            self.assertIn(b"413", buf.split(b"\r\n", 1)[0])
        finally:
            sock.close()

    def test_put_config_body_too_large_slow_trickle_is_bounded(self):
        # per-read timeout より短い間隔で送り続ける slow-trickle。
        # 総時間 deadline が実装されていないと read が制御を返さず handler が
        # 占有され続ける (read(n) は n バイト揃うまで内部で recv を繰り返すため)。
        # 「413 を読める」か「RST/EOF で接続が終わる」のどちらかが期限までに
        # 起きること = handler が期限付きで解放されることを固定する。413 の
        # 受信自体は RST で失われ得るので、このケースでは必須にしない
        # (DoS 保護を優先し、413 の契約は送信の速い既存テストで固定する)。
        import socket as _socket
        import threading as _threading
        import time as _time

        # 送信間隔 < per-read timeout にして「無通信 timeout では抜けない」状況を作る。
        # (per-read timeout は 0.1s。実装定数に依存させず literal で固定する。)
        trickle_interval = 0.02
        recv_timeout = 4.0
        release_deadline = 2.0  # 総時間 deadline (0.5s) + 十分な余裕
        sock = _socket.create_connection(("127.0.0.1", self.port), timeout=5)
        stop = _threading.Event()
        sent = [0]

        def trickle():
            end = _time.monotonic() + recv_timeout + 2.0
            while not stop.is_set() and _time.monotonic() < end:
                try:
                    sock.sendall(b"x")
                    sent[0] += 1
                except OSError:
                    return
                stop.wait(trickle_interval)

        sender = _threading.Thread(target=trickle, daemon=True)
        try:
            sock.sendall(
                ("PUT /api/config HTTP/1.1\r\n"
                 "Host: 127.0.0.1:" + str(self.port) + "\r\n"
                 "Content-Type: application/json\r\n"
                 "X-CSRF-Token: " + self.csrf_token + "\r\n"
                 "Content-Length: 1000000000\r\n"
                 "Connection: close\r\n\r\n").encode("ascii")
            )
            sender.start()
            sock.settimeout(recv_timeout)
            t0 = _time.monotonic()
            buf = b""
            closed = False
            while b"\r\n\r\n" not in buf:
                try:
                    chunk = sock.recv(4096)
                except _socket.timeout:
                    break
                except ConnectionResetError:
                    closed = True
                    break
                if not chunk:
                    closed = True
                    break
                buf += chunk
            elapsed = _time.monotonic() - t0
            first_status = buf.split(b"\r\n", 1)[0] if buf else b""
            self.assertLess(
                elapsed,
                release_deadline,
                "slow-trickle で handler が deadline 内に解放されなかった: elapsed=%.2fs sent=%d"
                % (elapsed, sent[0]),
            )
            self.assertTrue(buf or closed, "応答も接続終了も観測できなかった")
            # 413 以外の HTTP 応答を返してはいけない (RST/EOF は許容)。
            if first_status:
                self.assertIn(b"413", first_status)
        finally:
            stop.set()
            try:
                sock.close()
            except OSError:
                pass
            sender.join(timeout=1.0)

    def test_read_only_enforced(self):
        webui._Handler.read_only = True
        try:
            status, data = self._request("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}})
            self.assertEqual(status, 403)
        finally:
            webui._Handler.read_only = False

    def test_backoffs_clear(self):
        status, data = self._request("POST", "/api/backoffs/clear")
        self.assertEqual(status, 200)
        self.assertIn("cleared", data)

    def test_delete_backoff_traversal_rejected(self):
        status, data = self._request("DELETE", "/api/backoffs/..%2F..%2Fetc")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_agent")

    def test_stats_empty(self):
        status, data = self._request("GET", "/api/stats?days=3")
        self.assertEqual(status, 200)
        self.assertIn("days", data)

    def test_predictions_status_is_secret_safe(self):
        status, data = self._request("GET", "/api/predictions")
        self.assertEqual(status, 200)
        self.assertIn("remote", data)
        self.assertIn("worker", data)
        self.assertNotIn("TWITCH_PREDICTIONS_TOKEN", json.dumps(data))

    def test_predictions_action_rejects_unknown_action(self):
        status, data = self._request("POST", "/api/predictions/action", {"action": "shell"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_action")

    def test_stream_get_off_state(self):
        status, data = self._request("GET", "/api/stream")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["state"], "off")
        self.assertFalse(data["paused"])
        self.assertFalse(data["chat_paused"])

    def test_stream_stop_creates_marker_and_start_clears_it(self):
        webui.STREAM_START_WAIT_SEC = 1
        try:
            # stop: プロセスなし → 即完了、マーカー作成
            status, data = self._request("POST", "/api/stream", {"action": "stop"})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            self.assertEqual(data["state"], "paused")
            self.assertTrue((self.soren / "tmp/state/direct_stream.paused").is_file())
            # start: supervisor がいないので off のまま (マーカーは消える)
            status, data = self._request("POST", "/api/stream", {"action": "start"})
            self.assertEqual(status, 200)
            self.assertFalse((self.soren / "tmp/state/direct_stream.paused").exists())
            self.assertEqual(data["state"], "off")
            self.assertFalse(data["ok"])
            self.assertTrue(data.get("hint"))
        finally:
            webui.STREAM_START_WAIT_SEC = 20

    def test_stream_invalid_action_rejected(self):
        status, data = self._request("POST", "/api/stream", {"action": "restart"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_action")
        status, data = self._request("POST", "/api/stream", {})
        self.assertEqual(status, 400)

    def test_chat_toggle_roundtrip(self):
        status, data = self._request("POST", "/api/chat", {"action": "stop"})
        self.assertEqual(status, 200)
        self.assertTrue(data["chat_paused"])
        self.assertTrue((self.soren / "tmp/state/chat_worker.paused").is_file())
        status, data = self._request("GET", "/api/stream")
        self.assertTrue(data["chat_paused"])
        status, data = self._request("POST", "/api/chat", {"action": "start"})
        self.assertEqual(status, 200)
        self.assertFalse(data["chat_paused"])
        self.assertFalse((self.soren / "tmp/state/chat_worker.paused").exists())

    def test_chat_invalid_action_rejected(self):
        status, data = self._request("POST", "/api/chat", {"action": "pause"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_action")

    def test_stream_and_chat_read_only_enforced(self):
        webui._Handler.read_only = True
        try:
            status, _ = self._request("POST", "/api/stream", {"action": "stop"})
            self.assertEqual(status, 403)
            status, _ = self._request("POST", "/api/chat", {"action": "stop"})
            self.assertEqual(status, 403)
            self.assertFalse((self.soren / "tmp/state/direct_stream.paused").exists())
            self.assertFalse((self.soren / "tmp/state/chat_worker.paused").exists())
        finally:
            webui._Handler.read_only = False

    def test_index_includes_stream_tab(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertIn('data-tab="stream"', body)
        self.assertIn("/api/stream", body)

    def test_workers_stop_start_roundtrip(self):
        webui.WORKER_START_WAIT_SEC = 1
        try:
            # stop: プロセスなし → マーカー作成のみ
            status, data = self._request("POST", "/api/workers", {"worker": "prediction_worker", "action": "stop"})
            self.assertEqual(status, 200, data)
            self.assertTrue(data["ok"])
            self.assertTrue(data["paused"])
            self.assertFalse(data["term_sent"])
            self.assertTrue(data["stopped"])
            self.assertTrue((self.soren / "tmp/state/prediction_worker.paused").is_file())
            status, data = self._request("GET", "/api/workers")
            row = next(w for w in data["workers"] if w["worker"] == "prediction_worker")
            self.assertTrue(row["paused"])
            self.assertEqual(row["status"], "paused")
            # start: supervisor がいないので pid 出ない (マーカーは消える)
            status, data = self._request("POST", "/api/workers", {"worker": "prediction_worker", "action": "start"})
            self.assertEqual(status, 200, data)
            self.assertFalse(data["ok"])
            self.assertFalse((self.soren / "tmp/state/prediction_worker.paused").exists())
            self.assertTrue(data.get("hint"))
        finally:
            webui.WORKER_START_WAIT_SEC = 30

    def test_workers_stop_improve_terminates_job_tree(self):
        runtime = self.soren / "tmp/state/eloop_improve_runtime.test.sh"
        runtime.write_text("sleep 30 &\nwait $!\n", encoding="utf-8")
        runtime.chmod(0o755)
        proc = subprocess.Popen(["bash", str(runtime)])
        child_pid = None
        for _ in range(20):
            child_poll = subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True)
            fields = child_poll.stdout.split()
            if fields:
                child_pid = int(fields[0])
                break
            time.sleep(0.05)
        self.assertIsNotNone(child_pid)
        try:
            (self.soren / "tmp/state/improve_state.json").write_text(
                json.dumps({"status": "running", "pid": proc.pid}), encoding="utf-8"
            )
            (self.soren / "tmp/state/improve_daemon.pid").write_text(f"{proc.pid}\n", encoding="utf-8")
            webui.WORKER_STOP_WAIT_SEC = 1
            try:
                status, data = self._request("POST", "/api/workers", {"worker": "improve_daemon", "action": "stop"})
            finally:
                webui.WORKER_STOP_WAIT_SEC = 10
            self.assertEqual(status, 200, data)
            self.assertTrue(data["ok"])
            self.assertTrue(data["paused"])
            # 改善ジョブの root と sleep 子は孤児化せず停止する。
            self.assertTrue(data["job_stop"]["term_sent"])
            self.assertFalse(data["job_continues_in_background"])
            self.assertEqual(data["job_pid"], proc.pid)
            self.assertTrue(data["job_stop"]["stopped"])
            self.assertEqual(data["job_stop"]["remaining_pids"], [])
            self.assertFalse(webui._pid_is_active(child_pid))  # type: ignore[arg-type]
            imp = json.loads((self.soren / "tmp/state/improve_state.json").read_text(encoding="utf-8"))
            self.assertEqual(imp["status"], "idle")
            self.assertEqual(imp["pid"], 0)
            self.assertIn(proc.wait(timeout=5), (signal.SIGTERM, -signal.SIGTERM, 143))
            self.assertTrue((self.soren / "tmp/state/improve_daemon.paused").is_file())
        finally:
            proc.wait(timeout=5)

    def test_workers_stop_improve_ignores_non_improve_pid(self):
        proc = subprocess.Popen(["sleep", "30"])
        try:
            (self.soren / "tmp/state/improve_state.json").write_text(
                json.dumps({"status": "running", "pid": proc.pid}), encoding="utf-8"
            )
            self.assertIsNone(webui._active_improve_job_pid(self.soren))
            status, data = self._request("POST", "/api/workers", {"worker": "improve_daemon", "action": "stop"})
            self.assertEqual(status, 200, data)
            self.assertTrue(data["ok"])
            self.assertIsNone(data["job_pid"])
            self.assertFalse(data["job_continues_in_background"])
            self.assertEqual(proc.poll(), None)
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_workers_stop_improve_no_job(self):
        status, data = self._request("POST", "/api/workers", {"worker": "improve_daemon", "action": "stop"})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertFalse(data["job_continues_in_background"])

    def test_improve_job_command_guard_rejects_unrelated_process(self):
        proc = subprocess.Popen(["sleep", "30"])
        try:
            self.assertFalse(webui._pid_is_improve_job(proc.pid))
            (self.soren / "tmp/state/improve_state.json").write_text(
                json.dumps({"status": "running", "pid": proc.pid}), encoding="utf-8"
            )
            self.assertIsNone(webui._active_improve_job_pid(self.soren))
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_workers_invalid_worker_rejected(self):
        status, data = self._request("POST", "/api/workers", {"worker": "soren_loop", "action": "stop"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_worker")

    def test_workers_invalid_action_rejected(self):
        status, data = self._request("POST", "/api/workers", {"worker": "prediction_worker", "action": "restart"})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "invalid_action")

    def test_workers_read_only_enforced(self):
        webui._Handler.read_only = True
        try:
            status, _ = self._request("POST", "/api/workers", {"worker": "prediction_worker", "action": "stop"})
            self.assertEqual(status, 403)
            self.assertFalse((self.soren / "tmp/state/prediction_worker.paused").exists())
        finally:
            webui._Handler.read_only = False

    def test_workers_control_card_in_index(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertIn('id="wc-rows"', body)
        self.assertIn("/api/workers", body)

    def test_pid_matches_worker_process_unknown_worker(self):
        # 未知 worker は常に不許可 (誤殺防止のフォールトクローズ)
        self.assertFalse(webui._pid_matches_worker_process(12345, "unknown_worker"))

    # --- issue #43: RuntimeBackend 抽出 (read-only worker/status) ------------

    def test_workers_reports_unsupported_when_soviet_now_missing(self):
        """soviet_now 未配置 (eloop_lib.sh が無い) でも 200 で明示 unsupported を返す。"""
        eloop = self.soren / "eloop_lib.sh"
        eloop.unlink()
        try:
            status, data = self._request("GET", "/api/workers")
        finally:
            eloop.write_text("# x\n")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["workers"], [])
        self.assertTrue(data["unsupported"])
        self.assertEqual(data["capability"], "list_workers")
        self.assertIn("now", data)

    def test_game_state_reports_unsupported_when_soviet_now_missing(self):
        eloop = self.soren / "eloop_lib.sh"
        eloop.unlink()
        try:
            status, data = self._request("GET", "/api/game_state")
        finally:
            eloop.write_text("# x\n")
        self.assertEqual(status, 200, data)
        self.assertFalse(data["exists"])
        self.assertIsNone(data["data"])
        self.assertTrue(data["unsupported"])
        self.assertEqual(data["capability"], "get_status")

    def test_workers_snapshot_matches_legacy_read_path(self):
        """RuntimeBackend 経由 (既定) と legacy flag 経由の JSON が同値であること。

        受入条件「既存worker/status HTTP snapshotが同値です」の検証: リファクタ前
        と同一の実装 (_get_workers_status, legacy flag 経由) と、RuntimeBackend
        経由 (既定) の出力を同じ soren_root fixture から取得して比較する。
        """
        status_a, data_a = self._request("GET", "/api/workers")
        self.assertEqual(status_a, 200)
        os.environ[webui.LEGACY_RUNTIME_READS_ENV] = "1"
        try:
            status_b, data_b = self._request("GET", "/api/workers")
        finally:
            os.environ.pop(webui.LEGACY_RUNTIME_READS_ENV, None)
        self.assertEqual(status_b, 200)
        # issue #1225: 2回の読み取りはそれぞれ `now: int(time.time())` を打刻する
        # ため、秒境界をまたぐと 1 秒ずれて flake する。`now` は許容差つきで比べ、
        # それ以外 (workers snapshot 本体) を厳密比較する。
        now_a = data_a.pop("now", None)
        now_b = data_b.pop("now", None)
        self.assertEqual(data_a, data_b)
        self.assertIsInstance(now_a, int, f"now_a missing: {data_a!r}")
        self.assertIsInstance(now_b, int, f"now_b missing: {data_b!r}")
        self.assertLessEqual(abs(now_a - now_b), 2, f"now drifted too far: {now_a} vs {now_b}")

    def test_workers_snapshot_tolerates_now_second_boundary(self):
        """回帰 (#1225): 秒境界をまたいでも snapshot 比較が成立すること。"""
        # #3737: 1回目を実時刻で取ると、CI 負荷で処理が 1 秒を超えて秒境界を
        # またいだ場合に now_a が base の 1 秒前になり、差が 3 になって flake
        # する。両方を mock し、差がちょうど 2 の決定論的な回帰テストにする。
        base = int(time.time())
        with mock.patch.object(webui.time, "time", return_value=base):
            status_a, data_a = self._request("GET", "/api/workers")
        self.assertEqual(status_a, 200)
        with mock.patch.object(webui.time, "time", return_value=base + 2):
            status_b, data_b = self._request("GET", "/api/workers")
        self.assertEqual(status_b, 200)
        now_a = data_a.pop("now", None)
        now_b = data_b.pop("now", None)
        self.assertEqual(data_a, data_b)
        self.assertIsInstance(now_a, int)
        self.assertIsInstance(now_b, int)
        self.assertLessEqual(abs(now_a - now_b), 2)

    def test_game_state_snapshot_matches_legacy_read_path(self):
        (self.soren / "game_state.json").write_text(
            json.dumps({"state": "revolution", "score": 3}), encoding="utf-8"
        )
        status_a, data_a = self._request("GET", "/api/game_state")
        self.assertEqual(status_a, 200)
        self.assertTrue(data_a["exists"])
        os.environ[webui.LEGACY_RUNTIME_READS_ENV] = "1"
        try:
            status_b, data_b = self._request("GET", "/api/game_state")
        finally:
            os.environ.pop(webui.LEGACY_RUNTIME_READS_ENV, None)
        self.assertEqual(status_b, 200)
        self.assertEqual(data_a, data_b)

    def test_workers_legacy_flag_bypasses_unsupported_gate(self):
        """rollback: legacy flag はリファクタ前と同じ経路 (未配置チェック無し) に戻す。"""
        eloop = self.soren / "eloop_lib.sh"
        eloop.unlink()
        os.environ[webui.LEGACY_RUNTIME_READS_ENV] = "1"
        try:
            status, data = self._request("GET", "/api/workers")
        finally:
            os.environ.pop(webui.LEGACY_RUNTIME_READS_ENV, None)
            eloop.write_text("# x\n")
        self.assertEqual(status, 200, data)
        self.assertNotIn("unsupported", data)
        self.assertEqual(len(data["workers"]), 6)

    def test_game_state_legacy_flag_bypasses_unsupported_gate(self):
        eloop = self.soren / "eloop_lib.sh"
        eloop.unlink()
        os.environ[webui.LEGACY_RUNTIME_READS_ENV] = "1"
        try:
            status, data = self._request("GET", "/api/game_state")
        finally:
            os.environ.pop(webui.LEGACY_RUNTIME_READS_ENV, None)
            eloop.write_text("# x\n")
        self.assertEqual(status, 200, data)
        self.assertNotIn("unsupported", data)
        self.assertFalse(data["exists"])


    def test_audio_enqueue_and_list(self):
        status, data = self._request("POST", "/api/audio/enqueue", {"text": "読み上げテストです", "source": "webui_test"})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["dedup"])
        status, data = self._request("GET", "/api/audio/queue")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["count"], 1)
        self.assertIn("queue_dir", data)
        fname = data["items"][0]["filename"]
        self.assertTrue(fname.startswith("comment_announce_"))

    def test_audio_enqueue_dedup_http(self):
        status, data = self._request("POST", "/api/audio/enqueue", {"text": "重複テスト", "source": "webui_test"})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["dedup"])
        status, data = self._request("POST", "/api/audio/enqueue", {"text": "重複テスト", "source": "webui_test"})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["dedup"])

    def test_audio_enqueue_validation_http(self):
        status, data = self._request("POST", "/api/audio/enqueue", {"text": ""})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "validation_error")
        status, data = self._request("POST", "/api/audio/enqueue", {"text": "x", "source": "../etc"})
        self.assertEqual(status, 400)

    def test_audio_delete_item(self):
        status, data = self._request("POST", "/api/audio/enqueue", {"text": "削除対象", "source": "webui_test"})
        self.assertEqual(status, 200, data)
        fname = data["filename"]
        meta = webui._generation_meta_sidecar_path(self.soren / "tmp/.comment_queue" / fname)
        self.assertTrue(meta.is_file())
        status, data = self._request("DELETE", f"/api/audio/queue/{fname}")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["deleted"], fname)
        self.assertFalse(meta.exists())
        status, data = self._request("DELETE", f"/api/audio/queue/{fname}")
        self.assertEqual(status, 404)

    def test_audio_delete_miss_preserves_claimed_item_sidecars(self):
        qdir = self.soren / "tmp/.comment_queue"
        qdir.mkdir(parents=True, exist_ok=True)
        fname = "comment_announce_claimed_webui_test.txt"
        meta = qdir / "comment_announce_claimed_webui_test.meta.json"
        speaker = qdir / f"{fname}.speaker"
        meta.write_text('{"corner":"webui_test"}\n', encoding="utf-8")
        speaker.write_text("46", encoding="utf-8")

        status, data = self._request("DELETE", f"/api/audio/queue/{fname}")

        self.assertEqual(status, 404, data)
        self.assertTrue(meta.is_file())
        self.assertTrue(speaker.is_file())

    def test_audio_delete_traversal_rejected(self):
        status, data = self._request("DELETE", "/api/audio/queue/..%2F..%2Fetc%2Fpasswd.txt")
        self.assertEqual(status, 400)

    def test_audio_clear(self):
        _status, queued = self._request("POST", "/api/audio/enqueue", {"text": "クリア対象", "source": "webui_test"})
        meta = webui._generation_meta_sidecar_path(self.soren / "tmp/.comment_queue" / queued["filename"])
        self.assertTrue(meta.is_file())
        status, data = self._request("DELETE", "/api/audio/queue")
        self.assertEqual(status, 200, data)
        self.assertIn("cleared", data)
        status, data = self._request("GET", "/api/audio/queue")
        self.assertEqual(status, 200)
        self.assertEqual(data["count"], 0)
        self.assertFalse(meta.exists())

    def test_token_auth_required(self):
        self.g.webui.token = "supersecret123"
        try:
            status, data = self._request("GET", "/api/health")
            self.assertEqual(status, 401)
            status, data = self._request("GET", "/api/health", headers={"Authorization": "Bearer supersecret123"})
            self.assertEqual(status, 200)
            # 早期 return (401) でもログ記録の parsed 参照で例外にならないこと
            status, data = self._request("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}})
            self.assertEqual(status, 401)
            status, data = self._request("DELETE", "/api/backoffs/x")
            self.assertEqual(status, 401)
            status, data = self._request("POST", "/api/backoffs/clear")
            self.assertEqual(status, 401)
            status, data = self._request("POST", "/api/backoffs/clear", headers={"Authorization": "Bearer supersecret123"})
            self.assertEqual(status, 200)
        finally:
            self.g.webui.token = ""

    def test_query_token_not_accepted_even_if_correct(self):
        """issue #41: query token (?token=...) は正しい値でも受理しない。"""
        self.g.webui.token = "supersecret123"
        try:
            status, data = self._request("GET", "/api/health?token=supersecret123")
            self.assertEqual(status, 401, data)
        finally:
            self.g.webui.token = ""

    def test_wrong_bearer_token_rejected(self):
        self.g.webui.token = "supersecret123"
        try:
            status, data = self._request("GET", "/api/health", headers={"Authorization": "Bearer wrongtoken"})
            self.assertEqual(status, 401, data)
        finally:
            self.g.webui.token = ""

    def test_index_accessible_without_auth_even_when_token_set(self):
        """トップページはログインフォームを出すため token 未提示でも 200 で返す。"""
        self.g.webui.token = "supersecret123"
        try:
            self.client.request("GET", "/")
            res = self.client.getresponse()
            body = res.read().decode("utf-8")
            self.assertEqual(res.status, 200)
            self.assertIn("login-token-input", body)
        finally:
            self.g.webui.token = ""

    def test_index_page_has_no_location_search_token_reading(self):
        """issue #41: URL query から token を読んで sessionStorage へ入れる経路が無いこと。"""
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertNotIn("location.search", body)

    def test_access_log_does_not_contain_token(self):
        self.g.webui.token = "supersecret123"
        try:
            status, _ = self._request("GET", "/api/health?token=supersecret123")
            self.assertEqual(status, 401)
            status, _ = self._request("GET", "/api/health", headers={"Authorization": "Bearer supersecret123"})
            self.assertEqual(status, 200)
            status, _ = self._request("GET", "/api/health", headers={"Authorization": "Bearer wrongtoken"})
            self.assertEqual(status, 401)
        finally:
            self.g.webui.token = ""
        # 応答の受信だけでは handler の finally にあるログ書込みは完了しない。
        _assert_no_stuck_handlers(self, self.server.wait_for_handlers())
        log_file = self.soren / "tmp/debug/webui.log"
        self.assertTrue(log_file.is_file())
        content = log_file.read_text(encoding="utf-8")
        records = [json.loads(line) for line in content.splitlines()]
        self.assertCountEqual(
            [401, 200, 401],
            [row["status"] for row in records if row["event"] == "access" and row["path"] == "/api/health"],
        )
        self.assertNotIn("supersecret123", content)
        self.assertNotIn("wrongtoken", content)

    def test_unauthorized_error_body_does_not_contain_token(self):
        self.g.webui.token = "supersecret123"
        try:
            status, data = self._request("GET", "/api/health?token=supersecret123")
            self.assertEqual(status, 401)
            self.assertNotIn("supersecret123", json.dumps(data))
        finally:
            self.g.webui.token = ""


    # ---- corners / rotation: read-only view + one-off manual + latch recovery ----

    def _write_rotation_state(self, **overrides):
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        state = {
            "schema_version": 1,
            "seed": "DO-NOT-PUBLISH-SEED",
            "slot": 9,
            "history": [],
            "pending": {
                "corner": "nsnake",
                "phase": "dispatched",
                "selected_at": time.time() - 120,
                "request_id": "DO-NOT-PUBLISH-REQ",
                "prompt": "DO-NOT-PUBLISH-BODY",
            },
            "status": "recovery_required",
            "reason": "execution-or-state-unverified",
            "error_kind": "unexpected",
            "next_due_at": time.time() - 60,
            "last_seen_at": time.time() - 60,
            "last_slot_at": time.time() - 3600,
            "eligible": ["nsnake", "nethack"],
        }
        state.update(overrides)
        (run / "corner_rotation.json").write_text(json.dumps(state), encoding="utf-8")

    def _write_catalog_config(self):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            'enabled = true\n'
            'schedule_mode = "queue"\n'
            'cooldown_hours = 24.0\n'
            'corners = [\n'
            '  {id = "nsnake", adapter = "game", game = "nsnake"},\n'
            '  {id = "nethack", adapter = "nethack", game = "nethack"},\n'
            ']\n',
            encoding="utf-8",
        )

    def _write_paper_catalog_config(self):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            'enabled = true\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "paper", adapter = "paper", game = "paper-view"}]\n',
            encoding="utf-8",
        )

    def _write_hanjuku_catalog_config(self, *, enabled=True, paused=False, rotation=True):
        """#2024: hanjuku-hero is a non-CLI game started through the common queue."""
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            f'enabled = {str(rotation).lower()}\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "hanjuku-hero", adapter = "game", game = "hanjuku-hero", '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}}}]\n',
            encoding="utf-8",
        )
        games = Path(self.g.games_dir)
        games.mkdir(parents=True, exist_ok=True)
        (games / "hanjuku-hero.toml").write_text(
            '[game]\nname = "hanjuku-hero"\ntitle = "Hanjuku"\nadapter = "retroarch"\n'
            '[retroarch]\nrom = "games/roms/hanjuku-hero.sfc"\n',
            encoding="utf-8",
        )

    def _write_text_game_catalog_config(self):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            'enabled = true\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "text-game", adapter = "text_game", game = "text-game", '
            'games = ["ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console", "robots", "gnurobots", "twenty48", "minesweeper", "sokoban", "connect4", "astroterm", "chess-tui", "pokete", "wumpus", "awkaster", "astra"], '
            'target_matches_by_game = { nsnake = 1 }}]\n',
            encoding="utf-8",
        )

    def _write_weather_catalog_config(self, *, enabled=True, paused=False, rotation=True):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            f'enabled = {str(rotation).lower()}\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "weather", adapter = "weather", game = "weather-view", '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}, '
            'duration_minutes = 1, fetch_on_start = true, audio_enabled = false}]\n',
            encoding="utf-8",
        )

    def _write_newcorner_catalog_config(self, *, enabled=True, paused=False, production=True):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            'enabled = true\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "kenbun", adapter = "kenbun", game = "kenbun", '
            'games = ["geography-world-view"], '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}, '
            'duration_minutes = 1, audio_enabled = true, '
            f'production_enabled = {str(production).lower()}}}]\n',
            encoding="utf-8",
        )

    def _write_tsuitate_catalog_config(self, *, enabled=True, paused=False, rotation=True):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            f'enabled = {str(rotation).lower()}\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "tsuitate", adapter = "tsuitate", game = "tsuitate-view", '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}, '
            'manual_only = true}]\n',
            encoding="utf-8",
        )

    def _write_yoso_catalog_config(self, *, enabled=True, paused=False, rotation=True):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            f'enabled = {str(rotation).lower()}\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "yosou-oh", adapter = "yoso", game = "yosou-view", '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}, '
            'manual_only = true}]\n',
            encoding="utf-8",
        )

    def _write_doushi_catalog_config(self, *, enabled=True, paused=False, rotation=True):
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\n'
            f'enabled = {str(rotation).lower()}\n'
            'schedule_mode = "queue"\n'
            'corners = [{id = "doushi-card", adapter = "doushi", game = "doushi-view", '
            f'enabled = {str(enabled).lower()}, paused = {str(paused).lower()}, '
            'manual_only = true}]\n',
            encoding="utf-8",
        )

    def test_rotation_view_flags_wait_overdue_on_one_reason(self):
        # #4333: a wait held on one unchanged reason past next_due_at is the
        # wedge signal; the view must expose it for the overlay warning.
        self._write_catalog_config()
        now = time.time()
        self._write_rotation_state(
            status="waiting", pending=None,
            reason="other-corner-needs-finish-or-recovery",
            reason_since=now - 3600, next_due_at=now - 3600,
        )
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        rotation = view["rotation"]
        self.assertEqual(rotation["status"], "waiting")
        self.assertAlmostEqual(rotation["reason_since"], now - 3600, delta=1)
        self.assertIsNotNone(rotation["overdue"])
        self.assertEqual(rotation["overdue"]["reason_age_sec"], 3600)
        self.assertEqual(rotation["overdue"]["overdue_sec"], 3600)

        # A fresh reason inside the warn bound is not a wedge.
        self._write_rotation_state(
            status="waiting", pending=None,
            reason="other-corner-needs-finish-or-recovery",
            reason_since=now - 60, next_due_at=now - 3600,
        )
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertIsNone(view["rotation"]["overdue"])

    def test_weather_manual_start_reserves_without_dispatch_and_is_idempotent(self):
        self._write_weather_catalog_config()
        pending = {"corner": "nsnake", "phase": "dispatched",
                   "selected_at": time.time() - 120,
                   "request_id": "11111111-1111-4111-8111-111111111111"}
        self._write_rotation_state(status="running", pending=pending)
        ledger_path = Path(self.g.state_dir) / "corner_rotation.json"
        before = ledger_path.read_bytes()
        with mock.patch("docich.webui.subprocess.Popen") as popen, \
                mock.patch("docich.weather_corner.WeatherCornerManager.run_rotation") as run:
            first, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "weather", "confirm": True})
            inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
            owner = inbox.read_bytes()
            second, replay = self._request("POST", "/api/corners", {
                "action": "start", "corner": "weather", "confirm": True})
        self.assertEqual((first, second), (200, 200), (data, replay))
        self.assertEqual(data["status"], "queued")
        self.assertEqual(data["duration_minutes"], 1)
        self.assertEqual(data["corner"]["target"], "rotation")
        self.assertEqual(inbox.read_bytes(), owner)
        self.assertEqual(ledger_path.read_bytes(), before)
        self.assertNotIn("request_id", data)
        popen.assert_not_called()
        run.assert_not_called()
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "weather")
        self.assertNotIn(json.loads(owner)["request_id"], json.dumps(view))
        self.assertEqual(view["catalog"][0]["manual_mode"], "queue")
        self.assertTrue(view["catalog"][0]["manual"])

    def test_geography_manual_start_uses_common_queue_when_production_gate_is_open(self):
        self._write_newcorner_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch.dict(os.environ, {"DOCICH_NEW_CORNER_ENABLED": "1"}), \
                mock.patch("docich.new_corner_manager.NewCornerManager.run_rotation") as run, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "kenbun", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIsNone(data["duration_minutes"])
        self.assertEqual(data["corner"], {
            "id": "kenbun", "adapter": "kenbun",
            "game": "kenbun", "target": "rotation",
        })
        run.assert_not_called()
        popen.assert_not_called()
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "kenbun")
        row = view["catalog"][0]
        self.assertTrue(row["manual"])
        self.assertTrue(row["manual_start"])
        self.assertTrue(row["manual_stop"])
        self.assertEqual(row["manual_mode"], "queue")
        self.assertEqual(row["state_file"], "new_corner")

    def test_geography_manual_start_stays_closed_when_production_gate_is_closed(self):
        self._write_newcorner_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch.dict(os.environ, {"DOCICH_NEW_CORNER_ENABLED": "0"}):
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "kenbun", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "kenbun_manual_refused")
        self.assertFalse((Path(self.g.state_dir) / "corner_manual_queue.json").exists())

    def test_geography_manual_stop_requests_owned_finish(self):
        from docich.corner_rotation import CornerRotationManager, STOP_REQUEST_DIR
        self._write_newcorner_catalog_config()
        run_dir = Path(self.g.state_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        state = run_dir / "new_corner.json"
        state.write_text(json.dumps({"schema_version": 1, "status": "active",
                                     "game": "geography-world-view"}))
        before = state.read_bytes()
        with CornerRotationManager(self.g).locked() as acquired, \
                mock.patch("docich.game_switch.GameSwitchCoordinator.switch") as switch, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            self.assertTrue(acquired)
            status, data = self._request("POST", "/api/corners", {
                "action": "stop", "corner": "kenbun", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        marker = json.loads((run_dir / STOP_REQUEST_DIR / state.name).read_text())
        self.assertEqual(marker["state_file"], state.name)
        self.assertEqual(state.read_bytes(), before)
        switch.assert_not_called()
        popen.assert_not_called()
        _, view = self._request("GET", "/api/corners")
        self.assertEqual(view["corners"]["new_corner"]["status"], "active")

    def test_tsuitate_manual_start_uses_common_queue_and_stays_manual_only(self):
        self._write_tsuitate_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch("docich.tsuitate_corner.TsuitateCornerManager.eligible",
                        return_value=True), \
                mock.patch("docich.tsuitate_corner.TsuitateCornerManager.run_rotation") as run, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "tsuitate", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIsNone(data["duration_minutes"])
        self.assertEqual(data["corner"], {
            "id": "tsuitate", "adapter": "tsuitate",
            "game": "tsuitate-view", "target": "rotation",
        })
        run.assert_not_called()
        popen.assert_not_called()
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "tsuitate")
        self.assertTrue(view["catalog"][0]["manual_only"])
        self.assertEqual(view["catalog"][0]["manual_mode"], "queue")
        self.assertFalse(view["catalog"][0]["eligible"])

    def test_yosou_manual_start_uses_common_queue_and_stays_manual_only(self):
        self._write_yoso_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch("docich.yoso_corner.YosoCornerManager.run_rotation") as run, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "yosou-oh", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIsNone(data["duration_minutes"])
        self.assertEqual(data["corner"], {
            "id": "yosou-oh", "adapter": "yoso",
            "game": "yosou-view", "target": "rotation",
        })
        run.assert_not_called()
        popen.assert_not_called()
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "yosou-oh")
        self.assertTrue(view["catalog"][0]["manual_only"])
        self.assertEqual(view["catalog"][0]["manual_mode"], "queue")
        self.assertEqual(view["catalog"][0]["state_file"], "yoso_corner")
        self.assertFalse(view["catalog"][0]["eligible"])

    def test_yosou_manual_stop_before_start_uses_specific_error(self):
        self._write_yoso_catalog_config()
        status, data = self._request("POST", "/api/corners", {
            "action": "stop", "corner": "yosou-oh", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "yoso_not_active")

    def test_doushi_manual_start_uses_common_queue_and_stays_manual_only(self):
        self._write_doushi_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch("docich.doushi_corner.DoushiCornerManager.run_rotation") as run, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "doushi-card", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIsNone(data["duration_minutes"])
        self.assertEqual(data["corner"], {
            "id": "doushi-card", "adapter": "doushi",
            "game": "doushi-view", "target": "rotation",
        })
        run.assert_not_called()
        popen.assert_not_called()
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "doushi-card")
        self.assertTrue(view["catalog"][0]["manual_only"])
        self.assertEqual(view["catalog"][0]["manual_mode"], "queue")
        self.assertEqual(view["catalog"][0]["state_file"], "doushi_corner")
        self.assertFalse(view["catalog"][0]["eligible"])

    def test_doushi_manual_stop_before_start_uses_specific_error(self):
        self._write_doushi_catalog_config()
        status, data = self._request("POST", "/api/corners", {
            "action": "stop", "corner": "doushi-card", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "doushi_not_active")

    def test_tsuitate_corner_view_reports_end_reason_and_settled_result(self):
        self._write_tsuitate_catalog_config()
        state_dir = Path(self.g.state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "tsuitate_corner.json").write_text(json.dumps({
            "schema_version": 1, "game": "tsuitate-view", "status": "completed",
            "end_reason": "game-completed", "completed_at": time.time(),
            "beta_result": {"outcome": "win", "reason": "checkmate",
                            "endedAt": "2026-10-06T00:05:00.000Z", "moveNumber": 9,
                            "resultConfidence": "verified"},
        }), encoding="utf-8")
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        entry = view["corners"]["tsuitate_corner"]
        self.assertEqual(entry["end_reason"], "game-completed")
        self.assertEqual(entry["game_result"]["outcome"], "win")
        self.assertEqual(entry["game_result"]["moveNumber"], 9)

        # A record the projection cannot vouch for exposes neither the label nor
        # any part of the payload.
        (state_dir / "tsuitate_corner.json").write_text(json.dumps({
            "schema_version": 1, "game": "tsuitate-view", "status": "completed",
            "end_reason": "match-timeout",
            "beta_result": {"outcome": "victory", "yourPieces": [{"square": "5i"}]},
        }), encoding="utf-8")
        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        entry = view["corners"]["tsuitate_corner"]
        self.assertEqual(entry["end_reason"], "match-timeout")
        self.assertIsNone(entry["game_result"])
        self.assertNotIn("yourPieces", json.dumps(view))

    def test_tsuitate_manual_stop_before_start_uses_specific_error(self):
        self._write_tsuitate_catalog_config()
        with mock.patch("docich.tsuitate_corner.TsuitateCornerManager.eligible",
                        return_value=True):
            status, data = self._request("POST", "/api/corners", {
                "action": "stop", "corner": "tsuitate", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "tsuitate_not_active")

    def test_weather_manual_schedule_roundtrip_and_cancel(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="ready", pending=None, reason=None)
        trigger = time.time() + 600
        status, data = self._request("POST", "/api/corners", {
            "action": "schedule", "corner": "weather",
            "trigger_at": trigger, "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "scheduled")
        self.assertEqual(data["corner"]["target"], "rotation")
        self.assertAlmostEqual(data["trigger_at"], trigger, places=3)
        self.assertNotIn("request_id", data)

        inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
        raw = json.loads(inbox.read_text())
        self.assertEqual(raw["corner"], "weather")
        self.assertAlmostEqual(raw["trigger_at"], trigger, places=3)
        private_request = raw["request_id"]

        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        queued = view["rotation"]["queued_manual"]
        self.assertEqual(queued["corner"], "weather")
        self.assertTrue(queued["scheduled"])
        self.assertFalse(queued["due"])
        self.assertEqual(queued["blocked_reason"], "scheduled-manual-not-due")
        self.assertAlmostEqual(queued["trigger_at"], trigger, places=3)
        self.assertNotIn(private_request, json.dumps(view))

        status, cancelled = self._request("POST", "/api/corners", {
            "action": "cancel-schedule", "corner": "weather", "confirm": True})
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertFalse(inbox.exists())

    def test_runner_corner_schedule_uses_rotation_queue_without_spawning(self):
        self._write_catalog_config()
        trigger = time.time() + 900

        class FakeManager:
            def queue_manual(self, game, *, trigger_at=None):
                self.game = game
                self.trigger_at = trigger_at
                return {
                    "status": "scheduled", "corner": "nsnake",
                    "request_id": "PRIVATE-REQUEST", "trigger_at": trigger_at,
                }

            def cancel_scheduled_manual(self, game):
                raise AssertionError("not called")

        fake = FakeManager()
        with mock.patch("docich.corner_rotation.CornerRotationManager",
                        return_value=fake), \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "schedule", "corner": "nsnake",
                "trigger_at": trigger, "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(fake.game, "nsnake")
        self.assertAlmostEqual(fake.trigger_at, trigger, places=3)
        self.assertEqual(data["status"], "scheduled")
        self.assertNotIn("request_id", data)
        self.assertNotIn("PRIVATE-REQUEST", json.dumps(data))
        popen.assert_not_called()

    def test_manual_schedule_rejects_missing_past_and_naive_trigger(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="ready", pending=None, reason=None)
        for body, expected_status in (
            ({"action": "schedule", "corner": "weather", "confirm": True}, 400),
            ({"action": "schedule", "corner": "weather",
              "trigger_at": time.time() - 1, "confirm": True}, 409),
            ({"action": "schedule", "corner": "weather",
              "trigger_at": "2026-10-06T21:30:00", "confirm": True}, 400),
        ):
            with self.subTest(body=body):
                status, data = self._request("POST", "/api/corners", body)
                self.assertEqual(status, expected_status, data)
                self.assertFalse(
                    (Path(self.g.state_dir) / "corner_manual_queue.json").exists()
                )

    def test_index_contains_corner_schedule_controls(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        body = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        for marker in (
            'id="corners-schedule-at"',
            'id="corners-schedule"',
            'id="corners-cancel-schedule"',
            'action:"schedule"',
            'action:"cancel-schedule"',
            '"scheduled-manual-not-due"',
            "予想の完了待ち",
            "next_due（目安）",
        ):
            self.assertIn(marker, body)

    def test_weather_manual_start_respects_disabled_paused_and_recovery_gates(self):
        for options in ({"enabled": False}, {"paused": True}, {"rotation": False}, {}):
            with self.subTest(options=options):
                self._write_weather_catalog_config(**options)
                self._write_rotation_state(status="recovery_required" if not options else "ready",
                                           pending=None)
                status, data = self._request("POST", "/api/corners", {
                    "action": "start", "corner": "weather", "confirm": True})
                self.assertEqual(status, 409, data)
                self.assertFalse((Path(self.g.state_dir) / "corner_manual_queue.json").exists())

    def test_weather_manual_start_rejects_conflicting_queue_and_duration_override(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
        inbox.write_text(json.dumps({"corner": "paper", "selected_at": time.time(),
                                    "request_id": "11111111-1111-4111-8111-111111111111"}))
        before = inbox.read_bytes()
        status, data = self._request("POST", "/api/corners", {
            "action": "start", "corner": "weather", "confirm": True})
        self.assertEqual(status, 409, data)
        for duration in (True, 0, 5, 15):
            with self.subTest(duration=duration):
                status, data = self._request("POST", "/api/corners", {
                    "action": "start", "corner": "weather", "duration_minutes": duration,
                    "confirm": True})
                self.assertEqual(status, 400, data)
        self.assertEqual(inbox.read_bytes(), before)

    def test_weather_manual_stop_requests_owned_finish_while_rotation_lock_is_busy(self):
        from docich.corner_rotation import CornerRotationManager, STOP_REQUEST_DIR
        self._write_weather_catalog_config()
        run_dir = Path(self.g.state_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        state = run_dir / "weather_corner.json"
        state.write_text(json.dumps({"schema_version": 1, "status": "active",
                                     "game": "weather-view"}))
        before = state.read_bytes()
        with CornerRotationManager(self.g).locked() as acquired, \
                mock.patch("docich.game_switch.GameSwitchCoordinator.switch") as switch, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            self.assertTrue(acquired)
            status, data = self._request("POST", "/api/corners", {
                "action": "stop", "corner": "weather", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        marker = json.loads((run_dir / STOP_REQUEST_DIR / state.name).read_text())
        self.assertEqual(marker["state_file"], state.name)
        self.assertEqual(state.read_bytes(), before)
        switch.assert_not_called()
        popen.assert_not_called()
        _, view = self._request("GET", "/api/corners")
        self.assertEqual(view["catalog"][0]["state_file"], "weather_corner")
        self.assertEqual(view["corners"]["weather_corner"]["status"], "active")

    def test_weather_manual_stop_before_start_is_not_reported_as_stopped(self):
        self._write_weather_catalog_config()
        status, data = self._request("POST", "/api/corners", {
            "action": "stop", "corner": "weather", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "weather_not_active")

    def test_weather_manual_start_requires_confirmation_and_operator_identity(self):
        self._write_weather_catalog_config()
        status, data = self._request("POST", "/api/corners", {
            "action": "start", "corner": "weather"})
        self.assertEqual(status, 428, data)
        self.g.webui.read_only_token = "viewer-secret"
        try:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "weather", "confirm": True},
                headers={"Authorization": "Bearer viewer-secret"})
            self.assertEqual(status, 403, data)
        finally:
            self.g.webui.read_only_token = ""
        self.assertFalse((Path(self.g.state_dir) / "corner_manual_queue.json").exists())

    def _write_special_corner(self, status):
        Path(self.g.state_dir).mkdir(parents=True, exist_ok=True)
        (Path(self.g.state_dir) / "external_video_corner.json").write_text(json.dumps({
            "status": status, "start_request_id": "req-secret-1", "receiver_id": "rcv-secret-1",
            "started_at": 1000.0, "ends_at": 2000.0}), encoding="utf-8")

    def test_special_corner_end_requires_confirm_operator_and_a_running_corner(self):
        self._write_special_corner("active")
        status, data = self._request("POST", "/api/special-corner/end", {"confirm": False})
        self.assertEqual(status, 428, data)
        self.g.webui.read_only_token = "viewer-secret"
        try:
            status, data = self._request("POST", "/api/special-corner/end", {"confirm": True},
                                         headers={"Authorization": "Bearer viewer-secret"})
            self.assertEqual(status, 403, data)
        finally:
            self.g.webui.read_only_token = ""
        flag = Path(self.g.state_dir) / "external_video_stop.json"
        self.assertFalse(flag.exists())
        status, data = self._request("POST", "/api/special-corner/end", {"confirm": True})
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(flag.read_text()), {"start_request_id": "req-secret-1", "reason": "operator-end"})

    def test_special_corner_end_refuses_when_not_running_and_get_hides_ids(self):
        self._write_special_corner("completed")
        status, data = self._request("POST", "/api/special-corner/end", {"confirm": True})
        self.assertEqual(status, 409, data)
        self.assertFalse((Path(self.g.state_dir) / "external_video_stop.json").exists())
        self._write_special_corner("active")
        status, view = self._request("GET", "/api/special-corner")
        self.assertEqual(status, 200, view)
        self.assertTrue(view["can_end"])
        self.assertNotIn("req-secret-1", json.dumps(view))
        self.assertNotIn("rcv-secret-1", json.dumps(view))

    def _special_settings_body(self, **overrides):
        body = {"title": "ゲームA", "title_suffix": "初見クリアに挑戦", "category_id": "12345",
                "category_name": "Game A", "comment_prompt": "ゲームAの映像です。",
                "closing_prompt": "", "confirm": True}
        body.update(overrides)
        return body

    def test_special_corner_settings_default_save_and_viewer_read_only(self):
        status, view = self._request("GET", "/api/special-corner/settings")
        self.assertEqual(status, 200, view)
        self.assertTrue(view["is_default"])
        self.assertEqual(view["settings"]["title"], "Fly Me To The Home!")
        self.assertEqual(view["limits"]["comment_prompt"]["max"], 800)
        status, data = self._request("PUT", "/api/special-corner/settings",
                                     self._special_settings_body(confirm=False))
        self.assertEqual(status, 428, data)
        self.g.webui.read_only_token = "viewer-secret"
        try:
            status, data = self._request("PUT", "/api/special-corner/settings",
                                         self._special_settings_body(),
                                         headers={"Authorization": "Bearer viewer-secret"})
            self.assertEqual(status, 403, data)
            status, data = self._request("POST", "/api/special-corner/category-search", {"query": "x"},
                                         headers={"Authorization": "Bearer viewer-secret"})
            self.assertEqual(status, 403, data)
            status, view = self._request("GET", "/api/special-corner/settings",
                                         headers={"Authorization": "Bearer viewer-secret"})
            self.assertEqual(status, 200, view)
        finally:
            self.g.webui.read_only_token = ""
        self.assertFalse((Path(self.g.state_dir) / "special_corner.json").exists())
        status, data = self._request("PUT", "/api/special-corner/settings", self._special_settings_body())
        self.assertEqual(status, 200, data)
        self.assertEqual(data["settings"]["title"], "ゲームA")
        status, view = self._request("GET", "/api/special-corner/settings")
        self.assertFalse(view["is_default"])
        self.assertEqual(view["settings"]["category_id"], "12345")
        status, view = self._request("GET", "/api/special-corner")
        self.assertEqual(view["title"], "ゲームA")

    def test_special_corner_settings_validation_names_the_field(self):
        for field, value in (("title", "$HOME"), ("category_id", "12a"), ("comment_prompt", "x" * 801),
                             ("closing_prompt", "<b>")):
            with self.subTest(field=field):
                status, data = self._request("PUT", "/api/special-corner/settings",
                                             self._special_settings_body(**{field: value}))
                self.assertEqual(status, 400, data)
                self.assertEqual(data.get("field"), field)
        status, data = self._request("PUT", "/api/special-corner/settings",
                                     dict(self._special_settings_body(), extra="x"))
        self.assertEqual(status, 400, data)
        self.assertFalse((Path(self.g.state_dir) / "special_corner.json").exists())

    def test_special_corner_category_search_uses_resolve_only(self):
        from docich import special_corner
        with mock.patch.object(special_corner, "search_categories",
                               return_value=[{"id": "1", "name": "A"}]) as search:
            status, data = self._request("POST", "/api/special-corner/category-search", {"query": "A"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["candidates"], [{"id": "1", "name": "A"}])
        self.assertEqual(search.call_args.args[1], "A")
        status, data = self._request("POST", "/api/special-corner/category-search", {"query": "-x"})
        self.assertEqual(status, 400, data)
        with mock.patch.object(special_corner, "search_categories",
                               side_effect=special_corner.CategorySearchError("カテゴリ検索に失敗しました (rc=3)")):
            status, data = self._request("POST", "/api/special-corner/category-search", {"query": "A"})
        self.assertEqual(status, 502, data)
        status, data = self._request("POST", "/api/special-corner/category-search", {"query": "A", "x": 1})
        self.assertEqual(status, 400, data)

    def test_special_corner_category_search_releases_lock_before_error_response(self):
        # #2267: エラー応答を lock 保持中に送ると、応答直後に次を送るクライアントが
        # 解放前に到着して 429 search_busy を観測し得る。送信時点で未保持を固定する。
        from docich import webui

        observed = []
        original = webui._Handler._send_error_json

        def spy(handler, code, error, detail="", field=""):
            if code in (400, 502):
                observed.append(webui._SPECIAL_CATEGORY_SEARCH_LOCK.locked())
            return original(handler, code, error, detail, field)

        with mock.patch.object(webui._Handler, "_send_error_json", spy):
            status, data = self._request("POST", "/api/special-corner/category-search", {"query": "-x"})
        self.assertEqual(status, 400, data)
        self.assertEqual(observed, [False])

    def test_special_corner_manual_start_and_receiver_require_operator_and_confirm(self):
        from docich import special_corner
        with mock.patch.object(special_corner, "launch_corner") as launch, \
                mock.patch.object(special_corner, "prepare_receiver", return_value={"state": "launching"}) as prep, \
                mock.patch.object(special_corner, "stop_receiver", return_value={"state": "stopped"}) as stop:
            status, data = self._request("POST", "/api/special-corner/start", {})
            self.assertEqual(status, 428, data)
            status, data = self._request("POST", "/api/special-corner/receiver", {"action": "prepare"})
            self.assertEqual(status, 428, data)
            self.g.webui.read_only_token = "viewer-secret"
            try:
                for path, body in (("/api/special-corner/start", {"confirm": True}),
                                   ("/api/special-corner/receiver", {"action": "prepare", "confirm": True})):
                    status, data = self._request("POST", path, body,
                                                 headers={"Authorization": "Bearer viewer-secret"})
                    self.assertEqual(status, 403, data)
            finally:
                self.g.webui.read_only_token = ""
            launch.assert_not_called()
            prep.assert_not_called()
            status, data = self._request("POST", "/api/special-corner/receiver", {"action": "rm", "confirm": True})
            self.assertEqual(status, 400, data)
            status, data = self._request("POST", "/api/special-corner/receiver", {"action": "prepare", "confirm": True})
            self.assertEqual(status, 200, data)
            self.assertEqual(data["receiver"], {"state": "launching"})
            status, data = self._request("POST", "/api/special-corner/receiver", {"action": "stop", "confirm": True})
            self.assertEqual(status, 200, data)
            status, data = self._request("POST", "/api/special-corner/start", {"confirm": True})
            self.assertEqual(status, 200, data)
            self.assertNotIn("unit", data)
            launch.assert_called_once()
            prep.assert_called_once()
            stop.assert_called_once()

    def test_special_corner_start_refusal_is_409_with_reason(self):
        from docich import special_corner
        status, data = self._request("POST", "/api/special-corner/start", {"confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "receiver_not_ready")
        status, view = self._request("GET", "/api/special-corner")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["control"]["receiver"]["state"], "none")
        self.assertFalse(view["control"]["can_start"])
        with mock.patch.object(special_corner, "prepare_receiver",
                               side_effect=special_corner.SpecialCornerControlError("refused", "receiver is already reserved")):
            status, data = self._request("POST", "/api/special-corner/receiver", {"action": "prepare", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "refused")

    def test_soren91_renderer_mode_roundtrip_without_secrets(self):
        env_file = self.repo_root / "soren91.env"
        env_file.write_text(
            "SOREN91_MACOS_AGENT_BASE_URL=http://100.64.0.2:8787\n"
            "SOREN91_LOCAL_AGENT_TOKEN=mac-secret-token\n",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"DOCICH_SOREN91_ENV_FILE": str(env_file)}):
            status, data = self._request("GET", "/api/soren91/renderer")
            self.assertEqual(status, 200, data)
            self.assertEqual(data["mode"], "auto")
            self.assertEqual(data["order"], ["windows", "mac"])
            self.assertEqual(data["configured"], {"windows": False, "mac": True})
            self.assertIsNone(data["selection"])
            status, data = self._request("POST", "/api/soren91/renderer", {"mode": "mac"})
            self.assertEqual(status, 200, data)
            self.assertEqual(data["order"], ["mac"])
            status, data = self._request("POST", "/api/soren91/renderer", {"mode": "linux"})
            self.assertEqual(status, 400, data)
            from docich import soren91_renderer
            soren91_renderer.record_selection(
                self.g.state_dir, "g9-abc", "mac",
                [{"host": "windows", "error": "Windows agent に到達できません (URLError)"},
                 {"host": "mac", "error": None}],
            )
            status, data = self._request("GET", "/api/soren91/renderer")
        self.assertEqual(data["mode"], "mac")
        self.assertEqual(data["selection"]["host"], "mac")
        self.assertEqual([a["ok"] for a in data["selection"]["attempts"]], [False, True])
        self.assertNotIn("mac-secret-token", json.dumps(data))
        self.assertNotIn("100.64.0.2", json.dumps(data))

    def test_get_corners_keeps_queued_weather_separate_from_missing_manual_owner(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="waiting", pending=None,
            reason="manual-request-needs-resume-or-recovery",
            manual_pending={"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
                            "request_id": "PRIVATE-OWNER", "body": "PRIVATE-BODY"},
            queued_manual={"corner": "weather", "selected_at": time.time(),
                           "request_id": "PRIVATE-QUEUE"})
        run = Path(self.g.state_dir)
        # A sibling state must not attest ownership of the declared file.
        (run / "retro_corner.json").write_text(json.dumps({
            "rotation_request_id": "PRIVATE-OWNER", "status": "active"}))
        ledger = run / "corner_rotation.json"
        before = ledger.read_bytes()
        status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["rotation"]["pending"])
        self.assertEqual(data["rotation"]["queued_manual"]["corner"], "weather")
        self.assertEqual(data["rotation"]["manual_pending"], {
            "corner": "hanjuku-hero", "owner": "missing", "status": "unknown"})
        self.assertFalse(data["rotation"]["can_recover"])
        self.assertEqual(ledger.read_bytes(), before)
        for secret in ("PRIVATE-OWNER", "PRIVATE-QUEUE", "PRIVATE-BODY"):
            self.assertNotIn(secret, json.dumps(data))

    def test_get_corners_publishes_failed_corners_without_request_identity(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="waiting", pending=None,
            reason="failed-corner-slot-released",
            failed_corners=[
                {"corner": "tsuitate", "request_id": "PRIVATE-REQUEST", "at": time.time() - 60,
                 "resolution": "released-unverified", "reason_code": "failed-corner-slot-released",
                 "error_kind": "execution-unverified", "detail": "PRIVATE-DETAIL"},
                {"corner": "weather", "request_id": "PRIVATE-REQUEST-2", "at": time.time() - 30,
                 "resolution": "not-a-resolution", "error_kind": "not-a-kind"},
            ])
        ledger = Path(self.g.state_dir) / "corner_rotation.json"
        before = ledger.read_bytes()

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        failures = data["rotation"]["recent_failures"]
        self.assertEqual([row["corner"] for row in failures], ["tsuitate", "weather"])
        self.assertEqual(failures[0]["resolution"], "released-unverified")
        self.assertEqual(failures[0]["error_kind"], "execution-unverified")
        self.assertEqual(failures[1]["resolution"], "unknown")
        self.assertEqual(failures[1]["error_kind"], "unknown")
        self.assertEqual(ledger.read_bytes(), before)
        for secret in ("PRIVATE-REQUEST", "PRIVATE-DETAIL"):
            self.assertNotIn(secret, json.dumps(data))

    def test_get_corners_exposes_prediction_round_progress(self):
        self._write_weather_catalog_config()
        now = time.time()
        state_dir = self.soren / "tmp" / "state"
        state = state_dir / "current_prediction.json"
        state.write_text(json.dumps({
            "round_version": 2,
            "games_completed": 36,
            "max_games": 48,
            "created_at": now - 3600,
            "target_first_game": 10,
            "last_game_num": 60,
            "prediction_id": "PRIVATE-PREDICTION",
            "outcome_ids": ["PRIVATE-A", "PRIVATE-B", "PRIVATE-C", "PRIVATE-D"],
        }))
        os.utime(state, (now - 120, now - 120))
        (state_dir / "corner_boundary_prediction.json").write_text(
            json.dumps({"completed_at": now - 7200}))
        (state_dir / "prediction_retry").mkdir()
        (state_dir / "prediction_retry" / "resolve.json").write_text(json.dumps({
            "operation": "resolve", "attempt": 2,
            "next_retry_at": int(now + 300), "http_code": "401",
        }))
        (state_dir / "regression_check_in_progress").write_text("")

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        prediction = data["prediction"]
        self.assertIs(prediction["present"], True)
        self.assertIs(prediction["readable"], True)
        self.assertEqual(prediction["round_version"], 2)
        self.assertEqual(prediction["games_completed"], 36)
        self.assertEqual(prediction["max_games"], 48)
        self.assertEqual(prediction["remaining_games"], 12)
        self.assertIs(prediction["complete"], False)
        self.assertIsNone(prediction["settlement_pending"])
        self.assertEqual(prediction["progress_age_sec"], 120)
        self.assertIs(prediction["fence_present"], True)
        self.assertEqual(prediction["retry"]["attempt"], 2)
        self.assertEqual(prediction["retry"]["http_code"], "401")
        self.assertIs(prediction["retry"]["retry_active"], True)
        rendered = json.dumps(data)
        for secret in ("PRIVATE-PREDICTION", "PRIVATE-A", "PRIVATE-B", "PRIVATE-C", "PRIVATE-D"):
            self.assertNotIn(secret, rendered)

    def test_get_corners_flags_a_completed_prediction_awaiting_settlement(self):
        self._write_weather_catalog_config()
        now = time.time()
        state_dir = self.soren / "tmp" / "state"
        state = state_dir / "current_prediction.json"
        state.write_text(json.dumps({
            "round_version": 2, "games_completed": 48, "max_games": 48,
            "created_at": now - 7200, "prediction_id": "PRIVATE-PREDICTION",
        }))
        os.utime(state, (now - 600, now - 600))
        (state_dir / "corner_boundary_prediction.json").write_text(
            json.dumps({"completed_at": now - 3600}))

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        prediction = data["prediction"]
        self.assertIs(prediction["complete"], True)
        self.assertIs(prediction["settlement_pending"], True)
        self.assertGreaterEqual(prediction["settlement_pending_sec"], 590)
        self.assertNotIn("PRIVATE-PREDICTION", json.dumps(data))

    def test_get_corners_marks_a_latch_row_released_after_scheduler_settles_it(self):
        self._write_weather_catalog_config()
        now = time.time()
        self._write_rotation_state(
            status="waiting", pending=None, reason="not-due",
            failed_corners=[
                {"corner": "moon-buggy", "request_id": "PRIVATE-SETTLED",
                 "at": now - 120, "resolution": "recovery-required",
                 "reason_code": "execution-or-state-unverified",
                 "error_kind": "execution-error"},
                {"corner": "weather", "request_id": "PRIVATE-OPEN",
                 "at": now - 60, "resolution": "recovery-required",
                 "reason_code": "execution-or-state-unverified",
                 "error_kind": "execution-error"},
            ],
            released_requests={"moon-buggy": {"request_id": "PRIVATE-SETTLED",
                                              "at": now - 30}},
        )

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        failures = {row["corner"]: row for row in data["rotation"]["recent_failures"]}
        self.assertEqual(failures["moon-buggy"]["resolution"], "released-unverified")
        self.assertEqual(failures["weather"]["resolution"], "recovery-required")
        self.assertNotIn("PRIVATE-SETTLED", json.dumps(data))

    def test_get_corners_publishes_the_effective_interval_seconds(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="waiting", pending=None,
            reason="not-due", interval_seconds=3600)

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        self.assertEqual(data["rotation"]["interval_seconds"], 3600)

    def test_get_corners_publishes_the_bounded_auto_restore_budget(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="recovery_required", pending=None,
            reason="execution-or-state-unverified",
            failed_corners=[
                {"corner": "ninvaders", "request_id": "PRIVATE-REQUEST", "at": time.time() - 60,
                 "resolution": "recovery-required", "reason_code": "restore-recovery-exhausted",
                 "error_kind": "execution-error"},
            ],
            auto_restore={"request_id": "PRIVATE-REQUEST", "corner": "ninvaders",
                          "attempts": 3, "next_attempt_at": time.time() + 600,
                          "last_status": "failed", "exhausted_recorded": True})

        status, data = self._request("GET", "/api/corners")

        self.assertEqual(status, 200, data)
        rotation = data["rotation"]
        self.assertEqual(rotation["recent_failures"][0]["reason_code"],
                         "restore-recovery-exhausted")
        self.assertEqual(rotation["auto_restore"]["corner"], "ninvaders")
        self.assertEqual(rotation["auto_restore"]["attempts"], 3)
        self.assertEqual(rotation["auto_restore"]["attempt_limit"], 3)
        self.assertEqual(rotation["auto_restore"]["status"], "failed")
        self.assertNotIn("PRIVATE-REQUEST", json.dumps(data))

    def test_get_corners_manual_owner_requires_exact_declared_identity_and_fixed_status(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="waiting", pending=None,
            manual_pending={"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
                            "request_id": "PRIVATE-OWNER"})
        owner = Path(self.g.state_dir) / "retro_corner_manual.json"
        for request, state, expected_owner, expected_status in (
                ("OTHER-OWNER", "active", "mismatch", "unknown"),
                ("PRIVATE-OWNER", "failed", "matched", "failed"),
                ("PRIVATE-OWNER", "active", "matched", "active"),
                ("PRIVATE-OWNER", "PRIVATE-ERROR-TEXT", "matched", "unknown")):
            with self.subTest(state=state):
                owner.write_text(json.dumps({"rotation_request_id": request, "status": state}))
                status, data = self._request("GET", "/api/corners")
                self.assertEqual(status, 200, data)
                self.assertEqual(data["rotation"]["manual_pending"], {
                    "corner": "hanjuku-hero", "owner": expected_owner, "status": expected_status})
                self.assertNotIn("PRIVATE-", json.dumps(data))
        owner.write_text("{")
        _, data = self._request("GET", "/api/corners")
        self.assertEqual(data["rotation"]["manual_pending"]["owner"], "unreadable")

    def test_get_corners_manual_projection_never_reads_an_input_path(self):
        self._write_weather_catalog_config()
        self._write_rotation_state(status="waiting", pending=None,
            manual_pending={"corner": "PRIVATE-CORNER", "state_file": "../PRIVATE-FILE",
                            "request_id": "PRIVATE-OWNER"})
        with mock.patch.object(webui, "_load_json_file", wraps=webui._load_json_file) as read:
            status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["rotation"]["manual_pending"], {
            "corner": "unknown", "owner": "unknown", "status": "unknown"})
        self.assertFalse(any("PRIVATE-FILE" in str(call.args[0]) for call in read.call_args_list))
        self.assertNotIn("PRIVATE-", json.dumps(data))

    def test_get_corners_is_bounded_read_only_projection(self):
        self._write_catalog_config()
        self._write_rotation_state()
        run = self.repo_root / "run"
        (run / "game_switch.json").write_text(json.dumps({
            "phase": "ready",
            "active": {"game": "nsnake", "generation": 3},
            "last_result": {"status": "succeeded", "to_game": "nsnake"},
            "updated_at": "2026-09-23T05:00:00+09:00",
        }), encoding="utf-8")
        (run / "nethack_corner.json").write_text(json.dumps({
            "schema_version": 1, "status": "completed", "game": "nethack",
            "started_at": "2026-09-23T05:24:47+09:00", "target_matches": 3,
            "recovery_required": False,
        }), encoding="utf-8")
        status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        rotation = data["rotation"]
        self.assertEqual(rotation["status"], "recovery_required")
        self.assertTrue(rotation["latch"])
        self.assertTrue(rotation["can_recover"])
        self.assertEqual(rotation["error_kind"], "unexpected")
        self.assertEqual(rotation["slot"], 9)
        self.assertEqual(rotation["pending"]["corner"], "nsnake")
        self.assertEqual(rotation["pending"]["phase"], "dispatched")
        self.assertGreaterEqual(rotation["pending"]["age_sec"], 0)
        self.assertIn("nsnake", rotation["eligible"])
        self.assertEqual(rotation["schedule_mode"], "queue")
        self.assertEqual(rotation["cooldown_seconds"], 86400.0)
        self.assertTrue(rotation["enabled"])
        ids = {row["id"]: row for row in data["catalog"]}
        self.assertEqual(ids["nsnake"]["adapter"], "game")
        self.assertTrue(ids["nsnake"]["manual"])
        self.assertEqual(data["game_switch"]["active_game"], "nsnake")
        self.assertEqual(data["game_switch"]["active_generation"], 3)
        self.assertEqual(data["corners"]["nethack_corner"]["status"], "completed")
        self.assertIs(data["corners"]["nethack_corner"]["recovery_required"], False)
        self.assertGreaterEqual(data["corners"]["nethack_corner"]["started_at"], 0)
        # どの config / state を読んでいるか (basename のみ) を画面の警告用に出す
        self.assertEqual(data["source"]["config"], Path(self.g.config_path).name)
        self.assertEqual(data["source"]["state_dir"], "run")
        self.assertTrue(ids["nsnake"]["eligible"])
        self.assertEqual(ids["nethack"]["state_file"], "nethack_corner")
        # seed / request UUID / prompt は出さない (read-only でも泄漏しない)
        body = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("DO-NOT-PUBLISH", body)

    def test_get_corners_distinguishes_catalog_load_error_without_leaking_details(self):
        self._write_catalog_config()
        from docich.corner_catalog import CornerCatalogError
        with mock.patch("docich.corner_catalog.load_catalog",
                        side_effect=CornerCatalogError("DO-NOT-LEAK config path")):
            status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["catalog"], [])
        self.assertEqual(data["catalog_status"], "error")
        self.assertEqual(data["catalog_error"], "invalid_configuration")
        self.assertNotIn("DO-NOT-LEAK", json.dumps(data))

    def test_get_corners_reports_valid_empty_catalog(self):
        config_path = Path(self.g.config_path)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            '[corner_rotation]\n'
            'enabled = true\n'
            'corners = []\n',
            encoding="utf-8",
        )
        status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["catalog"], [])
        self.assertEqual(data["catalog_status"], "empty")
        self.assertIsNone(data["catalog_error"])

    def test_get_corners_reports_last_run_and_remaining_cooldown(self):
        self._write_catalog_config()
        now = time.time()
        self._write_rotation_state(history=[
            {"corner": "nsnake", "at": now - 3600, "source": "execution"},
            {"corner": "nsnake", "at": now - 7200, "source": "selection"},
            {"corner": "nethack", "at": now - 90000, "source": "execution"},
            {"corner": 7, "at": now},  # 不正行は無視
        ])
        status, data = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, data)
        ids = {row["id"]: row for row in data["catalog"]}
        self.assertAlmostEqual(ids["nsnake"]["last_run_at"], now - 3600, delta=1)
        # 24h cooldown: 1時間前に実行 → 残り約23時間
        self.assertAlmostEqual(ids["nsnake"]["cooldown_until"], now - 3600 + 86400, delta=1)
        # 25時間前 → cooldown 明け済みは None
        self.assertIsNone(ids["nethack"]["cooldown_until"])

    def test_page_explains_corner_usage(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        text = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        for marker in ('id="corners-catalog"', 'id="corners-summary"',
                       'id="corners-source-warn"', "使い方", "function updateCornerButtons",
                       '"all-corners-cooling-down"', '"clock-gap-quarantine"',
                       "catalogStatus===\"error\"", "invalid_configuration:",
                       "有効なコーナー定義がありません", "renderCornerCatalogMessage"):
            self.assertIn(marker, text)

    def test_post_corners_requires_confirm(self):
        # /api/corners は dangerous action: confirm なしは 428 (issue #42 と同じ)
        status, data = self._request("POST", "/api/corners",
                                     {"action": "start", "corner": "nsnake"})
        self.assertEqual(status, 428, data)
        self.assertEqual(data["error"], "confirmation_required")
        status, data = self._request("POST", "/api/corners", {"action": "recover"})
        self.assertEqual(status, 428, data)

    def test_post_corners_start_queues_hanjuku_through_common_coordinator(self):
        # #2024: 2026-10-11 に one-off runner が hanjuku-hero (retroarch) を
        # CLI 専用として拒否し、予約後に拒否したため rotation がラッチした。
        # Start は docich.hanjuku_corner / start-hanjuku と同じ
        # CornerRotationManager.queue_manual 経路で予約し、runner は起動しない。
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        ledger_path = Path(self.g.state_dir) / "corner_rotation.json"
        before = ledger_path.read_bytes()
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=["hanjuku-hero"]), \
                mock.patch("docich.retro_corner.RetroCornerManager.run_rotation") as run, \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "start", "corner": "hanjuku-hero", "duration_minutes": 5,
                 "confirm": True},
            )
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "queued")
        self.assertEqual(data["duration_minutes"], None)
        self.assertEqual(data["corner"], {
            "id": "hanjuku-hero", "adapter": "game", "game": "hanjuku-hero",
            "target": "rotation",
        })
        self.assertNotIn("pid", data)
        self.assertNotIn("log", data)
        run.assert_not_called()
        popen.assert_not_called()
        inbox = json.loads((Path(self.g.state_dir) / "corner_manual_queue.json").read_text())
        self.assertEqual(inbox["corner"], "hanjuku-hero")
        self.assertIsNone(inbox.get("trigger_at"))
        # 予約は queue_manual の durable write だけで、ledger の実行予約は
        # 次の tick が行う (ここで pending を作らない)。
        self.assertEqual(ledger_path.read_bytes(), before)

        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "hanjuku-hero")
        row = view["catalog"][0]
        self.assertTrue(row["manual"])
        self.assertTrue(row["manual_start"])
        self.assertTrue(row["manual_stop"])
        self.assertIsNone(row["manual_start_reason"])
        self.assertEqual(row["manual_mode"], "queue")
        # private request id は投影に出さない
        self.assertNotIn(inbox["request_id"], json.dumps(view))

    def test_post_corners_start_queues_text_game_parent_and_projects_subgames(self):
        self._write_text_game_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        playable = [
            "ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console",
            "robots", "gnurobots", "twenty48", "minesweeper", "sokoban", "connect4",
            "astroterm", "chess-tui", "pokete", "wumpus", "awkaster", "astra",
        ]
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=playable), \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "start", "corner": "text-game", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertEqual(data["corner"], {
            "id": "text-game", "adapter": "text_game", "game": "text-game",
            "target": "rotation",
        })
        popen.assert_not_called()
        inbox = json.loads((Path(self.g.state_dir) / "corner_manual_queue.json").read_text())
        self.assertEqual(inbox["corner"], "text-game")
        self.assertNotIn("game", inbox)

        status, view = self._request("GET", "/api/corners")
        self.assertEqual(status, 200, view)
        row = view["catalog"][0]
        self.assertEqual(row["manual_mode"], "queue")
        self.assertEqual(row["state_file"], "retro_corner")
        self.assertEqual(row["games"], playable)
        self.assertEqual(view["rotation"]["queued_manual"]["corner"], "text-game")

    def test_text_game_state_present_matches_only_catalog_subgames(self):
        self._write_text_game_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        from docich.webui import _corner_catalog_row, _corner_state_present
        row = _corner_catalog_row(self.g, "text-game")
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "active", "game": "nsnake",
        }), encoding="utf-8")
        self.assertIsNotNone(_corner_state_present(self.g, "retro_corner", row))
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "active", "game": "hanjuku-hero",
        }), encoding="utf-8")
        self.assertIsNone(_corner_state_present(self.g, "retro_corner", row))

    def test_post_corners_stop_text_game_prefers_concrete_manual_runner(self):
        self._write_text_game_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / "retro_corner_manual.json").write_text(json.dumps({
            "status": "active", "game": "nsnake",
        }), encoding="utf-8")
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "active", "game": "bastet",
        }), encoding="utf-8")
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4248
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "text-game", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich-retro-corner-manual"), argv)
        self.assertEqual(argv[argv.index("--game") + 1], "nsnake")
        self.assertEqual(data["corner"]["target"], "manual")
        self.assertEqual(data["corner"]["game"], "nsnake")

    def test_post_corners_stop_text_game_routes_base_rotation_to_base_cli(self):
        self._write_text_game_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / "retro_corner_manual.json").write_text(json.dumps({
            "status": "completed", "game": "nsnake",
        }), encoding="utf-8")
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "restoring", "game": "bastet",
        }), encoding="utf-8")
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4249
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "text-game", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich"), argv)
        self.assertIn("retro-corner", argv)
        self.assertEqual(argv[-1], "stop")
        self.assertEqual(data["corner"]["target"], "base")

    def test_post_corners_stop_text_game_rejects_foreign_retro_state(self):
        self._write_text_game_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "active", "game": "hanjuku-hero",
        }), encoding="utf-8")
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "text-game", "confirm": True},
            )
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "text_game_not_active")
        popen.assert_not_called()

    def test_post_corners_new_game_requires_confirmation_and_preserves_other_modes(self):
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        ledger = Path(self.g.state_dir) / "corner_rotation.json"
        before = ledger.read_bytes()
        payload = {"action": "new-game", "corner": "hanjuku-hero"}
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=["hanjuku-hero"]), \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", payload)
            self.assertEqual(status, 428, data)
            inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
            self.assertFalse(inbox.exists())
            payload["confirm"] = True
            for _ in range(2):
                status, data = self._request("POST", "/api/corners", payload)
                self.assertEqual(status, 200, data)
                self.assertEqual(data["action"], "new-game")
            queued = inbox.read_bytes()
            self.assertTrue(json.loads(queued)["new_game"])
            for action in ("start", "resume-latest"):
                status, data = self._request("POST", "/api/corners", {
                    "action": action, "corner": "hanjuku-hero", "confirm": True})
                self.assertEqual(status, 409, data)
                self.assertEqual(inbox.read_bytes(), queued)
            popen.assert_not_called()
        self.assertEqual(ledger.read_bytes(), before)

    def test_post_corners_new_game_refuses_other_games(self):
        self._write_catalog_config()
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "new-game", "corner": "nsnake", "confirm": True})
        self.assertEqual(status, 400, data)
        self.assertEqual(data["error"], "new_game_unsupported")
        popen.assert_not_called()

    def test_hanjuku_start_is_idempotent_while_the_same_reservation_waits(self):
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=["hanjuku-hero"]), \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            first, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-hero", "confirm": True})
            owner = inbox.read_bytes()
            second, replay = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-hero", "confirm": True})
        self.assertEqual((first, second), (200, 200), (data, replay))
        self.assertEqual(data["status"], "queued")
        self.assertEqual(replay["status"], "queued")
        # 同じ予約の再送は書き換えない (request id も時刻も変わらない)
        self.assertEqual(inbox.read_bytes(), owner)
        popen.assert_not_called()

    def test_hanjuku_start_uses_catalog_id_not_game_name_for_receipt(self):
        self._write_hanjuku_catalog_config()
        path = Path(self.g.config_path)
        path.write_text(path.read_text().replace('id = "hanjuku-hero"', 'id = "hanjuku-slot"'))
        self._write_rotation_state(status="ready", pending=None)
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=["hanjuku-hero"]):
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-slot", "confirm": True})
        self.assertEqual(status, 200, data)
        inbox = json.loads((Path(self.g.state_dir) / "corner_manual_queue.json").read_text())
        self.assertEqual(inbox["corner"], "hanjuku-slot")

    def test_hanjuku_start_rejects_another_request_for_the_same_corner(self):
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
        inbox.write_text(json.dumps({"corner": "hanjuku-hero", "request_id": "old-request"}))
        before = inbox.read_bytes()
        with mock.patch("docich.corner_rotation.CornerRotationManager.queue_manual",
                        return_value={"status": "queued", "corner": "hanjuku-hero",
                                      "request_id": "new-request"}):
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-hero", "confirm": True})
        self.assertEqual(status, 500, data)
        self.assertEqual(data["error"], "hanjuku_start_unverified")
        self.assertNotIn("new-request", json.dumps(data))
        self.assertEqual(inbox.read_bytes(), before)

    def test_hanjuku_start_refusal_never_latches_the_rotation(self):
        # 予約前検証 (#2024): 拒否は reservation を書く前に起き、rotation の
        # ledger を変更しない。ここが runner 方式の退行 (予約後拒否→ラッチ) の
        # 回帰テスト。
        cases = (
            ("recovery-required",
             {"status": "recovery_required", "pending": None}, {}, 409),
            ("rotation-disabled",
             {"status": "ready", "pending": None}, {"rotation": False}, 409),
            ("corner-disabled",
             {"status": "ready", "pending": None}, {"enabled": False}, 409),
        )
        for name, state, config_kwargs, expected in cases:
            with self.subTest(case=name):
                self._write_hanjuku_catalog_config(**config_kwargs)
                self._write_rotation_state(**state)
                ledger_path = Path(self.g.state_dir) / "corner_rotation.json"
                before = ledger_path.read_bytes()
                inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
                self.assertFalse(inbox.exists())
                with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                                return_value=["hanjuku-hero"]), \
                        mock.patch("docich.webui.subprocess.Popen") as popen:
                    status, data = self._request("POST", "/api/corners", {
                        "action": "start", "corner": "hanjuku-hero", "confirm": True})
                self.assertEqual(status, expected, data)
                self.assertEqual(data["error"], "hanjuku_manual_refused")
                self.assertNotIn("request_id", json.dumps(data))
                popen.assert_not_called()
                # 拒否は durable な予約も rotation の latch も作らない
                self.assertEqual(ledger_path.read_bytes(), before)
                self.assertFalse(inbox.exists())
                persisted = json.loads(before)
                self.assertEqual(persisted["status"], state["status"])
                self.assertIsNone(persisted.get("manual_pending"))
                self.assertIsNone(persisted.get("queued_manual"))

    def test_hanjuku_start_conflicting_reservation_is_refused_unchanged(self):
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)
        inbox = Path(self.g.state_dir) / "corner_manual_queue.json"
        inbox.write_text(json.dumps({
            "corner": "weather", "selected_at": time.time(),
            "request_id": "11111111-1111-4111-8111-111111111111",
        }), encoding="utf-8")
        before = inbox.read_bytes()
        with mock.patch("docich.retro_corner.RetroCornerManager._playable_games",
                        return_value=["hanjuku-hero"]), \
                mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-hero", "confirm": True})
        self.assertEqual(status, 409, data)
        self.assertEqual(data["error"], "hanjuku_manual_refused")
        popen.assert_not_called()
        self.assertEqual(inbox.read_bytes(), before)

    def test_hanjuku_start_reports_unverified_without_a_durable_reservation(self):
        # ok は「試した」ではなく状態ファイルで決める (recover と同じ契約)。
        # coordinator が成功を返しても予約が実在しなければ成功にしない。
        self._write_hanjuku_catalog_config()
        self._write_rotation_state(status="ready", pending=None)

        class LyingManager:
            def queue_manual(self, game):
                return {"status": "queued", "corner": "hanjuku-hero",
                        "request_id": "PRIVATE-REQUEST"}

        with mock.patch("docich.corner_rotation.CornerRotationManager",
                        return_value=LyingManager()) as manager:
            status, data = self._request("POST", "/api/corners", {
                "action": "start", "corner": "hanjuku-hero", "confirm": True})
        self.assertEqual(status, 500, data)
        self.assertEqual(data["error"], "hanjuku_start_unverified")
        self.assertNotIn("PRIVATE-REQUEST", json.dumps(data))
        manager.assert_called_once()

    def test_post_corners_start_refuses_other_non_cli_game_without_dispatch(self):
        # hanjuku-hero 以外の非CLIゲームは従来どおり runner へ dispatch しない
        # (予約前拒否)。hanjuku の queue 経路へ巻き込まないことを固定する。
        path = Path(self.g.config_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '[corner_rotation]\nenabled = true\nschedule_mode = "queue"\n'
            'corners = [{id = "retro-other", adapter = "game", game = "retro-other"}]\n',
            encoding="utf-8",
        )
        games = Path(self.g.games_dir)
        games.mkdir(parents=True, exist_ok=True)
        (games / "retro-other.toml").write_text(
            '[game]\nname = "retro-other"\ntitle = "Retro Other"\nadapter = "retroarch"\n'
            '[retroarch]\nrom = "games/roms/retro-other.sfc"\n',
            encoding="utf-8",
        )
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "start", "corner": "retro-other", "duration_minutes": 5,
                 "confirm": True},
            )
        self.assertEqual(status, 400, data)
        popen.assert_not_called()
        self.assertFalse((Path(self.g.state_dir) / "corner_manual_queue.json").exists())

    def test_hanjuku_start_is_never_handed_to_the_cli_one_off_runner(self):
        # #2024 の二重防御: POST 経路は queue へ行くが、argv builder 自体も
        # 非CLIゲームを one-off runner へ渡さない。予約後に拒否してラッチする
        # 退行 (2026-10-11) を将来の呼び出し元でも閉じる。
        self._write_hanjuku_catalog_config()
        with self.assertRaisesRegex(ValueError, "one-off runner では手動開始できません"):
            webui._corner_manual_argv(self.g, "hanjuku-hero", "start", 5)

    def test_post_corners_start_dispatches_reviewed_one_off_runner(self):
        self._write_catalog_config()
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4242
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "start", "corner": "nsnake", "duration_minutes": 7,
                 "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich-retro-corner-manual"), argv)
        # runner は webui と同じ config を読む (既定 config だと別 state_dir を操作する)
        self.assertEqual(argv[1:3], ["--config", str(self.g.config_path)])
        self.assertEqual(argv[3], "start")
        self.assertIn("--game", argv)
        self.assertIn("nsnake", argv)
        self.assertIn("--duration-minutes", argv)
        self.assertIn("7", argv)
        kwargs = popen.call_args.kwargs
        self.assertIs(kwargs.get("start_new_session"), True)
        self.assertNotIn("shell", kwargs)  # list exec only: corner id は exec list 渡し
        self.assertEqual(data["pid"], 4242)
        self.assertEqual(data["corner"]["id"], "nsnake")
        self.assertTrue(data["log"].startswith("tmp/logs/"))

    def test_post_corners_stop_and_validation(self):
        self._write_catalog_config()
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4243
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "nethack", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich-nethack-corner-manual"), argv)
        self.assertEqual(argv[1:3], ["--config", str(self.g.config_path)])
        self.assertEqual(argv[3], "stop")
        self.assertNotIn("--duration-minutes", argv)  # stop には分数を渡さない

        for bad in (
            {"action": "start", "corner": "../../etc/passwd", "confirm": True},
            {"action": "start", "corner": "unknown-corner", "confirm": True},
            {"action": "start", "corner": "nsnake", "duration_minutes": 0, "confirm": True},
            {"action": "start", "corner": "nsnake", "duration_minutes": 61, "confirm": True},
            {"action": "launch", "corner": "nsnake", "confirm": True},
        ):
            with self.subTest(bad=bad), mock.patch("docich.webui.subprocess.Popen") as popen:
                status, data = self._request("POST", "/api/corners", bad)
                self.assertEqual(status, 400, (bad, data))
                popen.assert_not_called()

    def test_manual_corner_launchers_are_executable(self):
        """Popen は bin/*-corner-manual を直接 exec する。実行 bit が落ちると
        本番で [Errno 13] Permission denied → 500 corner_dispatch_failed になる。"""
        bin_dir = Path(webui.__file__).resolve().parents[2] / "bin"
        launchers = {
            **{adapter: spec[0] for adapter, spec in webui._CORNER_MANUAL_LAUNCHERS.items()},
            "paper-restore": "docich-paper-corner-restore",
        }
        for adapter, launcher in launchers.items():
            path = bin_dir / launcher
            with self.subTest(adapter=adapter, launcher=launcher):
                self.assertTrue(path.is_file(), path)
                self.assertTrue(os.access(path, os.X_OK), f"{path} is not executable")

    def test_post_corners_stop_routes_base_busy_to_base_cli(self):
        """ローテーションが base state（retro_corner 等）で稼働中は手動 runner ではなく
        base 停止 CLI へ渡す。手動記録が terminal のまま base が restoring だと、
        従来は manual stop が no-op でコーナーを止められなかった。"""
        self._write_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "restoring", "game": "nsnake",
        }), encoding="utf-8")
        (run / "retro_corner_manual.json").write_text(json.dumps({
            "status": "completed", "game": "unknown",
        }), encoding="utf-8")
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4244
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "nsnake", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich"), argv)
        self.assertIn("retro-corner", argv)
        self.assertEqual(argv[-1], "stop")
        self.assertEqual(data["corner"].get("target"), "base")

    def test_post_corners_stop_restores_active_paper_when_manual_record_is_stale(self):
        """Stale manual failures must not hide a scheduled PAPER run.

        The scheduled PAPER runner has no ``paper-corner stop`` CLI; stopping
        it must use the dedicated restore command, which stops its service and
        restores the recorded previous game.
        """
        self._write_paper_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        for manual_status in ("failed", "recovery_required"):
            for base_status in ("active", "restoring"):
                with self.subTest(manual_status=manual_status, base_status=base_status):
                    (run / "paper_corner.json").write_text(json.dumps({
                        "status": base_status, "game": "paper-view",
                    }), encoding="utf-8")
                    (run / "paper_corner_manual.json").write_text(json.dumps({
                        "status": manual_status, "game": "paper-view",
                    }), encoding="utf-8")
                    with mock.patch("docich.webui.subprocess.Popen") as popen:
                        popen.return_value.pid = 4246
                        status, data = self._request(
                            "POST", "/api/corners",
                            {"action": "stop", "corner": "paper", "confirm": True},
                        )
                    self.assertEqual(status, 200, data)
                    argv = popen.call_args.args[0]
                    self.assertEqual(argv, [
                        str(self.repo_root / "bin" / "docich-paper-corner-restore"),
                        "--config", str(self.g.config_path),
                    ])
                    self.assertEqual(data["corner"].get("target"), "base")

    def test_post_corners_stop_prefers_manual_when_manual_busy(self):
        self._write_catalog_config()
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        (run / "retro_corner_manual.json").write_text(json.dumps({
            "status": "active", "game": "nsnake",
        }), encoding="utf-8")
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "active", "game": "nsnake",
        }), encoding="utf-8")
        with mock.patch("docich.webui.subprocess.Popen") as popen:
            popen.return_value.pid = 4245
            status, data = self._request(
                "POST", "/api/corners",
                {"action": "stop", "corner": "nsnake", "confirm": True},
            )
        self.assertEqual(status, 200, data)
        argv = popen.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich-retro-corner-manual"), argv)
        self.assertEqual(argv[3], "stop")
        self.assertEqual(data["corner"].get("target"), "manual")

    def test_failed_hanjuku_base_stop_can_retry_only_the_current_runtime(self):
        self._write_catalog_config()
        config = Path(self.g.config_path)
        config.write_text(config.read_text().replace('nsnake', 'hanjuku-hero'))
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        expected = {"game": "hanjuku-hero", "runtime_id": "g358-current",
                    "generation": 358, "lease_id": "current-lease"}
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "failed", "game": "hanjuku-hero", "bot_identity": expected,
            "last_error_code": "timeout",
        }))
        for generation, retry in ((358, True), (359, False)):
            (run / "game_switch.json").write_text(json.dumps({
                "phase": "ready", "active": {**expected, "generation": generation},
            }))
            status, data = self._request("GET", "/api/corners")
            self.assertEqual(status, 200)
            self.assertEqual(data["corners"]["retro_corner"]["stop_retryable"], retry)
            with mock.patch("docich.webui.subprocess.Popen") as popen:
                popen.return_value.pid = 4247
                status, data = self._request("POST", "/api/corners", {
                    "action": "stop", "corner": "hanjuku-hero", "confirm": True,
                })
            self.assertEqual(status, 200)
            self.assertEqual(data["corner"]["target"], "base" if retry else "manual")

    def test_corner_state_present_filters_other_game_and_unknown(self):
        run = self.repo_root / "run"
        run.mkdir(parents=True, exist_ok=True)
        self._write_catalog_config()
        from docich.webui import _corner_catalog_row, _corner_state_present
        row_hanjuku = _corner_catalog_row(self.g, "nsnake")  # game adapter row
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "restoring", "game": "nsnake",
        }), encoding="utf-8")
        present = _corner_state_present(self.g, "retro_corner", row_hanjuku)
        self.assertIsNotNone(present)
        # 別ゲームの base は別コーナー行へ表示しない
        (run / "retro_corner.json").write_text(json.dumps({
            "status": "restoring", "game": "other",
        }), encoding="utf-8")
        self.assertIsNone(_corner_state_present(self.g, "retro_corner", row_hanjuku))
        # game=unknown の手動記録はどの game 行にも紐づかない
        (run / "retro_corner_manual.json").write_text(json.dumps({
            "status": "completed", "game": "unknown",
        }), encoding="utf-8")
        self.assertIsNone(
            _corner_state_present(self.g, "retro_corner_manual", row_hanjuku)
        )

    def test_page_exposes_base_and_manual_state_helpers(self):
        self.client.request("GET", "/")
        res = self.client.getresponse()
        text = res.read().decode("utf-8")
        self.assertEqual(res.status, 200)
        for marker in (
            "function baseStateOf",
            "function displayStateOf",
            "function stopStateOf",
            "CORNER_MANUAL_STOP",
            "稼働/手動の状態",
        ):
            self.assertIn(marker, text)

    def test_post_corners_recover_never_edits_the_ledger_itself(self):
        self._write_rotation_state()
        completed = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='{"status":"waiting","reason":"execution-pending","resumed":true}\n',
            stderr="",
        )
        with mock.patch("docich.webui.subprocess.run", return_value=completed) as run:
            status, data = self._request(
                "POST", "/api/corners", {"action": "recover", "confirm": True})
        self.assertEqual(status, 200, data)
        argv = run.call_args.args[0]
        self.assertTrue(argv[0].endswith("bin/docich"), argv)
        self.assertIn("corner-rotation", argv)
        self.assertIn("recover", argv)
        # CLI を mock しているため ledger は webui 一切書き換えていない
        kept = json.loads((self.repo_root / "run" / "corner_rotation.json").read_text())
        self.assertEqual(kept["status"], "recovery_required")
        self.assertEqual(kept["seed"], "DO-NOT-PUBLISH-SEED")
        # latch が残る以上「成功」とは言わない (成否 = latch が消えたか)
        self.assertFalse(data["ok"])
        self.assertFalse(data["latch_resolved"])
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["outcome"].get("status"), "waiting")

        # CLI が latch を解いた後 (exit 0) なら成功
        self._write_rotation_state(status="waiting", reason="execution-pending",
                                   pending=None, error_kind=None)
        with mock.patch("docich.webui.subprocess.run", return_value=completed):
            status, data = self._request(
                "POST", "/api/corners", {"action": "recover", "confirm": True})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertTrue(data["latch_resolved"])


class TestAccessLogSynchronization(unittest.TestCase):
    def test_token_check_waits_for_post_response_access_logs(self):
        case = TestHttpHandlers("test_access_log_does_not_contain_token")
        case.setUp()
        self.addCleanup(case.tearDown)
        _assert_no_stuck_handlers(self, case.server.wait_for_handlers())
        log_file = case.soren / "tmp/debug/webui.log"
        # setup の CSRF ログがあっても、対象リクエストの完了待ちは省略できない。
        setup_log = log_file.read_text(encoding="utf-8")
        self.assertIn('"path": "/api/csrf"', setup_log)

        release_logs = threading.Event()
        log_held = threading.Event()
        checkpoint = threading.Event()
        finished = threading.Event()
        errors = []
        log_timeouts = []
        original_log = webui._log_request
        original_wait = case.server.wait_for_handlers

        def delayed_log(soren_root, method, path, status, latency_ms, extra=""):
            if path == "/api/health":
                log_held.set()
                if not release_logs.wait(timeout=10):
                    log_timeouts.append(path)
            original_log(soren_root, method, path, status, latency_ms, extra)

        def wait_for_handlers(*args, **kwargs):
            checkpoint.set()
            return original_wait(*args, **kwargs)

        def check_tokens():
            try:
                case.test_access_log_does_not_contain_token()
            except Exception as exc:
                errors.append(exc)
            finally:
                finished.set()
                checkpoint.set()

        checker = threading.Thread(target=check_tokens, daemon=True)
        with mock.patch.object(webui, "_log_request", side_effect=delayed_log), \
                mock.patch.object(case.server, "wait_for_handlers", side_effect=wait_for_handlers):
            checker.start()
            try:
                # 待ちへ到達するか検査が終了するまで待つ。sleep による競合再現ではない。
                self.assertTrue(checkpoint.wait(timeout=5), "token check did not reach its checkpoint")
                self.assertTrue(log_held.wait(timeout=5), "health access logs were not held after the response")
                self.assertFalse(finished.is_set(), "token check finished before the access logs were written")
                self.assertEqual(setup_log, log_file.read_text(encoding="utf-8"))
            finally:
                release_logs.set()
                checker.join(timeout=5)

        self.assertFalse(checker.is_alive(), "token check thread did not finish")
        self.assertEqual([], log_timeouts, "access log hold timed out before release")
        self.assertEqual([], errors, "token check failed after releasing the access logs")
        records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        self.assertCountEqual(
            [401, 200, 401],
            [row["status"] for row in records if row["event"] == "access" and row["path"] == "/api/health"],
        )

    def test_authz_check_waits_for_post_response_audit_logs(self):
        case = TestMutationGuard("test_authz_audit_event_logged_without_secret_or_body")
        case.setUp()
        self.addCleanup(case.tearDown)
        _assert_no_stuck_handlers(self, case.server.wait_for_handlers())
        log_file = case.soren / "tmp/debug/webui.log"

        release_logs = threading.Event()
        log_held = threading.Event()
        checkpoint = threading.Event()
        finished = threading.Event()
        errors = []
        log_timeouts = []
        original_log = webui._log_authz_event
        original_wait = case.server.wait_for_handlers

        def delayed_log(soren_root, method, path, identity, decision, reason=""):
            if decision == "deny" and reason == "invalid_origin":
                log_held.set()
                if not release_logs.wait(timeout=10):
                    log_timeouts.append(path)
            original_log(soren_root, method, path, identity, decision, reason)

        def wait_for_handlers(*args, **kwargs):
            checkpoint.set()
            return original_wait(*args, **kwargs)

        def check_authz():
            try:
                case.test_authz_audit_event_logged_without_secret_or_body()
            except Exception as exc:
                errors.append(exc)
            finally:
                finished.set()
                checkpoint.set()

        checker = threading.Thread(target=check_authz, daemon=True)
        with mock.patch.object(webui, "_log_authz_event", side_effect=delayed_log), \
                mock.patch.object(case.server, "wait_for_handlers", side_effect=wait_for_handlers):
            checker.start()
            try:
                # invalid_origin は応答送信後に audit event を書く。検証が handler
                # 完了の同期点へ到達するまでは終わらないことを決定的に確認する。
                self.assertTrue(checkpoint.wait(timeout=5), "authz check did not reach its checkpoint")
                self.assertTrue(log_held.wait(timeout=5), "invalid_origin audit log was not held after the response")
                self.assertFalse(finished.is_set(), "authz check finished before the audit log was written")
            finally:
                release_logs.set()
                checker.join(timeout=5)

        self.assertFalse(checker.is_alive(), "authz check thread did not finish")
        self.assertEqual([], log_timeouts, "authz log hold timed out before release")
        self.assertEqual([], errors, "authz check failed after releasing the audit logs")
        records = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(
            any(r.get("event") == "authz" and r.get("decision") == "deny" and r.get("reason") == "invalid_origin"
                for r in records)
        )


class _PostResponseWriterHandler(webui._Handler):
    """応答を返した後に書く handler (``_guard_mutation`` の audit event 相当)。

    応答送信後に ``post_response_started`` を set し、``release_post_response``
    が set されるまで保留する。テスト側はこれで「handler が応答後の書込み途中に
    いる」状態を決定的に作れる。解放後の書込み先は tmp 配下なので、後片付けが
    先に tmp を消せば書込みが失敗する (= full-suite flake の再現)。
    """

    POST_RESPONSE_PATH = "/test/post-response-write"
    WRITE_RELATIVE = "tmp/debug/post-response-audit.json"

    def do_GET(self):
        if self.path != self.POST_RESPONSE_PATH:
            return super().do_GET()
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()
        self.server.post_response_started.set()
        if not self.server.release_post_response.wait(timeout=5):
            return
        target = Path(self.soren_root) / self.WRITE_RELATIVE
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("post-response write completed", encoding="utf-8")


class TestHttpHandlerTeardownWaitsForPostResponseWriter(unittest.TestCase):
    """応答後に書く handler が残っていても、後片付けが先に tmp を消さないこと。

    PR #2340 の full-suite flake (``OSError [Errno 39] Directory not empty``) の
    決定的な回帰テスト。daemon handler は ``server_close()`` で join されないため、
    完了を待たずに tmp を消すと rmtree と応答後の書込みが競合する。
    """

    def test_cleanup_waits_for_handler_that_writes_after_the_response(self):
        import http.client

        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = repo_root / "soren"
            (soren / "tmp/state").mkdir(parents=True)
            g = _make_global(repo_root)
            handler = type("_PostResponseWriterTestHandler", (_PostResponseWriterHandler,), {})
            handler.g = g
            handler.soren_root = soren
            handler.read_only = False
            handler.start_time = time.time()
            server = _tracking_server_class()(("127.0.0.1", 0), handler)
            server.post_response_started = threading.Event()
            server.release_post_response = threading.Event()
            serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
            serve_thread.start()
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            stop_result = {}
            stopped = threading.Event()

            def _stop_server():
                try:
                    stop_result["stuck"] = _shutdown_test_server(server, serve_thread)
                except Exception as exc:  # pragma: no cover - assertion で理由を出す
                    stop_result["error"] = exc
                finally:
                    stopped.set()

            stopper = threading.Thread(target=_stop_server, daemon=True)
            stopper_started = False
            try:
                conn.request("GET", _PostResponseWriterHandler.POST_RESPONSE_PATH)
                res = conn.getresponse()
                self.assertEqual(200, res.status)
                res.read()
                self.assertTrue(
                    server.post_response_started.wait(timeout=5),
                    "handler did not reach the post-response write",
                )

                stopper.start()
                stopper_started = True
                # 応答後 writer は保留中なので、後片付けはここで完了してはならない。
                # 完了するなら handler を待たずに tmp を消した (= 競合) ということ。
                self.assertFalse(
                    stopped.wait(timeout=1.0),
                    "teardown removed the tmp dir without waiting for the post-response writer",
                )
                self.assertTrue(
                    soren.exists(),
                    "handler の完了前に tmp dir が消えた",
                )
            finally:
                server.release_post_response.set()
                if stopper_started:
                    stopper.join(timeout=5)
                else:
                    _shutdown_test_server(server, serve_thread)
                conn.close()

            self.assertNotIn("error", stop_result, stop_result.get("error"))
            self.assertEqual([], stop_result.get("stuck"), "in-flight handler did not finish")
            written = soren / _PostResponseWriterHandler.WRITE_RELATIVE
            self.assertEqual(
                "post-response write completed",
                written.read_text(encoding="utf-8"),
            )


class TestMutationGuard(TestHttpHandlers):
    """issue #42: Host/Origin allowlist・CSRF token・Content-Type・read-only identity・
    dangerous action の再確認・CORS wildcard+credentials 不可・authorization audit event。"""

    def test_cross_origin_origin_header_rejected(self):
        status, data = self._request(
            "PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}}, headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403, data)
        self.assertEqual(data["error"], "invalid_origin")

    def test_same_origin_loopback_origin_accepted(self):
        status, data = self._request(
            "PUT",
            "/api/config",
            {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(status, 200, data)

    def test_invalid_host_header_rejected(self):
        status, data = self._request(
            "PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}}, headers={"Host": "evil.example"}
        )
        self.assertEqual(status, 400, data)
        self.assertEqual(data["error"], "invalid_host")

    def test_missing_csrf_token_rejected(self):
        import json as _json

        body = _json.dumps({"values": {"AI_AGENT_BACKOFF_SEC": "900"}, "confirm": True}).encode("utf-8")
        self.client.request("PUT", "/api/config", body=body, headers={"Content-Type": "application/json"})
        res = self.client.getresponse()
        data = json.loads(res.read().decode("utf-8"))
        self.assertEqual(res.status, 403, data)
        self.assertEqual(data["error"], "csrf_missing")

    def test_invalid_csrf_token_rejected(self):
        status, data = self._request(
            "PUT",
            "/api/config",
            {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
            headers={"X-CSRF-Token": "garbage.notavalidmac"},
        )
        self.assertEqual(status, 403, data)
        self.assertEqual(data["error"], "csrf_invalid")

    def test_expired_csrf_token_rejected(self):
        secret = webui._Handler.csrf_secret
        self.assertTrue(secret)
        expired = webui._make_csrf_token(secret, ttl=-10)
        status, data = self._request(
            "PUT",
            "/api/config",
            {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
            headers={"X-CSRF-Token": expired},
        )
        self.assertEqual(status, 403, data)
        self.assertEqual(data["error"], "csrf_expired")

    def test_content_type_required_for_json_mutation(self):
        import json as _json

        body = _json.dumps({"values": {"AI_AGENT_BACKOFF_SEC": "900"}, "confirm": True}).encode("utf-8")
        self.client.request(
            "PUT",
            "/api/config",
            body=body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": self.csrf_token},
        )
        res = self.client.getresponse()
        data = json.loads(res.read().decode("utf-8"))
        self.assertEqual(res.status, 415, data)
        self.assertEqual(data["error"], "invalid_content_type")

    def test_cross_origin_form_style_request_rejected(self):
        """HTML <form> は Origin を送りかつ Content-Type を application/json にできない。
        Origin 不一致か Content-Type 拒否のいずれかで弾かれることを確認する
        (issue #42 の cross-origin form CSRF 対策)。"""
        import json as _json

        body = _json.dumps({"worker": "prediction_worker", "action": "stop", "confirm": True}).encode("utf-8")
        self.client.request(
            "POST",
            "/api/workers",
            body=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://evil.example",
            },
        )
        res = self.client.getresponse()
        data = json.loads(res.read().decode("utf-8"))
        self.assertIn(res.status, (403, 415))
        self.assertFalse((self.soren / "tmp/state/prediction_worker.paused").exists())

    def test_read_only_identity_rejects_all_mutations(self):
        self.g.webui.read_only_token = "viewersecret1"
        headers = {"Authorization": "Bearer viewersecret1"}
        try:
            status, data = self._request(
                "PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}}, headers=dict(headers)
            )
            self.assertEqual(status, 403, data)
            self.assertEqual(data["error"], "read_only")
            status, data = self._request(
                "POST", "/api/workers", {"worker": "prediction_worker", "action": "stop"}, headers=dict(headers)
            )
            self.assertEqual(status, 403, data)
            status, data = self._request("DELETE", "/api/backoffs/x", headers=dict(headers))
            self.assertEqual(status, 403, data)
            self.assertFalse((self.soren / "tmp/state/prediction_worker.paused").exists())
            # GET (read) は viewer token でも成功する
            status, data = self._request("GET", "/api/health", headers=dict(headers))
            self.assertEqual(status, 200, data)
        finally:
            self.g.webui.read_only_token = ""

    def test_operator_token_unaffected_when_read_only_token_also_configured(self):
        self.g.webui.token = "operatorsecret1"
        self.g.webui.read_only_token = "viewersecret1"
        try:
            status, data = self._request(
                "PUT",
                "/api/config",
                {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
                headers={"Authorization": "Bearer operatorsecret1"},
            )
            self.assertEqual(status, 200, data)
        finally:
            self.g.webui.token = ""
            self.g.webui.read_only_token = ""

    def test_dangerous_actions_require_confirmation(self):
        import json as _json

        for method, path, payload in (
            ("POST", "/api/workers", {"worker": "prediction_worker", "action": "stop"}),
            ("POST", "/api/stream", {"action": "stop"}),
            ("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}}),
        ):
            body = _json.dumps(payload).encode("utf-8")
            self.client.request(
                method,
                path,
                body=body,
                headers={"Content-Type": "application/json", "X-CSRF-Token": self.csrf_token},
            )
            res = self.client.getresponse()
            data = json.loads(res.read().decode("utf-8"))
            self.assertEqual(res.status, 428, (method, path, data))
            self.assertEqual(data["error"], "confirmation_required")
        self.assertFalse((self.soren / "tmp/state/prediction_worker.paused").exists())
        self.assertFalse((self.soren / "tmp/state/direct_stream.paused").exists())

    def test_confirm_header_alternative_to_body_field(self):
        status, data = self._request(
            "POST",
            "/api/workers",
            {"worker": "prediction_worker", "action": "stop", "confirm": False},
            headers={"X-Docich-Confirm": "1"},
        )
        self.assertEqual(status, 200, data)

    def test_cors_reflects_allowed_origin_not_wildcard(self):
        self.g.webui.allow_cors = True
        try:
            origin = f"http://127.0.0.1:{self.port}"
            self.client.request("GET", "/api/health", headers={"Origin": origin})
            res = self.client.getresponse()
            res.read()
            self.assertEqual(res.getheader("Access-Control-Allow-Origin"), origin)
            self.assertIsNone(res.getheader("Access-Control-Allow-Credentials"))
        finally:
            self.g.webui.allow_cors = False

    def test_cors_omits_header_for_disallowed_origin(self):
        self.g.webui.allow_cors = True
        try:
            self.client.request("GET", "/api/health", headers={"Origin": "http://evil.example"})
            res = self.client.getresponse()
            res.read()
            self.assertIsNone(res.getheader("Access-Control-Allow-Origin"))
            self.assertNotEqual(res.getheader("Access-Control-Allow-Origin"), "*")
        finally:
            self.g.webui.allow_cors = False

    def test_reverse_proxy_style_headers_do_not_bypass_missing_auth(self):
        """実 Tailscale は使えないため、X-Forwarded-* / Host ヘッダを模した経路で代替する
        (issue #42 受入条件: reverse proxy/Tailscale 等の実経路で未認証access拒否)。
        実 Tailscale serve での挙動そのものは未確認。"""
        self.g.webui.token = "supersecret123"
        try:
            status, data = self._request(
                "PUT",
                "/api/config",
                {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
                headers={
                    "X-Forwarded-Host": "myhost.mytailnet.ts.net",
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-For": "100.64.0.5",
                },
            )
            self.assertEqual(status, 401, data)
        finally:
            self.g.webui.token = ""

    def test_forwarded_host_header_does_not_satisfy_host_allowlist(self):
        """X-Forwarded-Host は信頼しない: 実際の Host が不正なら、たとえ
        X-Forwarded-Host が正しいホスト名を装っていても invalid_host で拒否する
        (loopback 直結の攻撃者が任意の X-Forwarded-* を偽装できるため)。"""
        status, data = self._request(
            "PUT",
            "/api/config",
            {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
            headers={"Host": "evil.example", "X-Forwarded-Host": "127.0.0.1"},
        )
        self.assertEqual(status, 400, data)
        self.assertEqual(data["error"], "invalid_host")

    def test_authz_audit_event_logged_without_secret_or_body(self):
        self.g.webui.token = "supersecret123"
        # #972: pin the clock so the numeric `ts` contains the body value's
        # "900" substring (ts = 1790082626). Asserting on the raw file text
        # also matched that timestamp (and `latency_ms`, e.g. 1900), so the
        # test failed only at certain wall-clock times even though nothing
        # leaked. The body value may only appear in the string fields, so
        # inspect those parsed fields and skip the numeric metadata.
        pinned_ts = 1790082626
        self.assertIn("900", str(pinned_ts))
        try:
            with mock.patch.object(webui.time, "time", return_value=float(pinned_ts)):
                self._request("PUT", "/api/config", {"values": {"AI_AGENT_BACKOFF_SEC": "900"}}, headers={"Origin": "http://evil.example"})
                self._request(
                    "PUT",
                    "/api/config",
                    {"values": {"AI_AGENT_BACKOFF_SEC": "900"}},
                    headers={"Authorization": "Bearer supersecret123"},
                )
        finally:
            self.g.webui.token = ""
        # invalid_origin は拒否応答を送った後に authz event を書く。HTTP 応答の
        # 受信完了だけでは書込み完了を意味しないため、ログを読む前に fixture が
        # 追跡する in-flight handler を有限時間だけ待つ。
        _assert_no_stuck_handlers(self, self.server.wait_for_handlers())
        log_file = self.soren / "tmp/debug/webui.log"
        lines = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        authz = [r for r in lines if r.get("event") == "authz"]
        self.assertTrue(authz)
        self.assertTrue(any(r["decision"] == "deny" and r["reason"] == "invalid_origin" for r in authz))
        self.assertTrue(any(r["decision"] == "allow" and r["identity"] == "operator" for r in authz))
        raw = log_file.read_text(encoding="utf-8")
        self.assertNotIn("supersecret123", raw)
        self.assertNotIn("AI_AGENT_BACKOFF_SEC", raw)
        # `ts` and `latency_ms` are wall-clock metadata, so they may match
        # "900" by chance (epoch seconds, or e.g. latency 1900). `status` is
        # an int chosen by the handler -- never body-derived -- and this
        # codebase returns no 9xx code at all.
        numeric_metadata = {"ts", "latency_ms", "status"}
        for record in lines:
            for key, value in record.items():
                if key in numeric_metadata:
                    continue
                self.assertNotIn(
                    "900",
                    json.dumps(value, ensure_ascii=False),
                    f"body value leaked into audit field {key}: {record}",
                )
            self.assertNotIn(
                "900",
                json.dumps(sorted(record.keys()), ensure_ascii=False),
                f"body key leaked into audit record keys: {record}",
            )


class TestWebUIConfig(unittest.TestCase):
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = _make_global(Path(tmp))
            self.assertEqual(g.webui.bind, "127.0.0.1")
            self.assertEqual(g.webui.port, 8787)
            self.assertEqual(g.webui.token_env, "DOCICH_WEBUI_TOKEN")
            self.assertFalse(g.webui.read_only)

    def test_load_from_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            toml = """[webui]
bind = "0.0.0.0"
port = 9000
read_only = true
"""
            (repo_root / "docich.toml").write_text(toml, encoding="utf-8")
            g = config.load_global(repo_root, config_path=repo_root / "docich.toml")
            self.assertEqual(g.webui.bind, "0.0.0.0")
            self.assertEqual(g.webui.port, 9000)
            self.assertTrue(g.webui.read_only)

    def test_invalid_port_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            toml = '[webui]\nport = 80\n'
            (repo_root / "docich.toml").write_text(toml, encoding="utf-8")
            with self.assertRaises(config.ConfigError):
                config.load_global(repo_root, config_path=repo_root / "docich.toml")


if __name__ == "__main__":
    unittest.main()


class TestVoiceEndpoints(unittest.TestCase):
    """/api/voice/endpoints: chain status + actions backed by docich.speech state."""

    def _soren(self, urls="http://mac:50021,http://desk:50021,http://127.0.0.1:50021") -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        soren = Path(tmp.name) / "soren"
        (soren / "tmp/state").mkdir(parents=True)
        (soren / ".env").write_text(
            f"VOICEVOX_URLS={urls}\nVOICEVOX_BACKOFF_BASE_SEC=30\nVOICEVOX_BACKOFF_MULT=2\n", encoding="utf-8"
        )
        return soren

    def test_status_reads_env_chain_and_state_file(self):
        soren = self._soren()
        data = webui._get_voice_endpoints(soren)
        self.assertEqual([e["url"] for e in data["endpoints"]], ["http://mac:50021", "http://desk:50021", "http://127.0.0.1:50021"])
        self.assertEqual(data["urls_source"], "VOICEVOX_URLS")
        self.assertEqual(data["state_file"], str(soren / "tmp/state/voicevox_endpoints.json"))
        self.assertEqual(data["backoff"]["base_sec"], 30.0)
        self.assertTrue(all(e["status"] == "ready" for e in data["endpoints"]))

    def test_actions_update_shared_state(self):
        soren = self._soren()
        res = webui._voice_endpoint_action(soren, "disable", "http://desk:50021")
        rows = {r["url"]: r for r in res["endpoints"]}
        self.assertEqual(rows["http://desk:50021"]["status"], "disabled")
        # the synth-side config resolves to the same state file -> same view
        cfg = speech.SpeechConfig.from_env(env={"VOICEVOX_URLS": "http://mac:50021,http://desk:50021"}, soren_root=soren)
        self.assertEqual([i["url"] for i in speech.plan_endpoints(cfg)], ["http://mac:50021"])
        speech.record_failure(cfg, "http://mac:50021", "boom")
        data = webui._get_voice_endpoints(soren)
        rows = {r["url"]: r for r in data["endpoints"]}
        self.assertEqual(rows["http://mac:50021"]["status"], "backoff")
        self.assertEqual(rows["http://mac:50021"]["failures"], 1)
        webui._voice_endpoint_action(soren, "reset", "http://mac:50021")
        webui._voice_endpoint_action(soren, "enable", "http://desk:50021")
        data = webui._get_voice_endpoints(soren)
        self.assertTrue(all(r["status"] == "ready" for r in data["endpoints"]))
        self.assertTrue(any(e["event"] == "enable" for e in data["events"]))

    def test_action_validation(self):
        soren = self._soren()
        with self.assertRaises(ValueError):
            webui._voice_endpoint_action(soren, "explode", "")
        with self.assertRaises(ValueError):
            webui._voice_endpoint_action(soren, "disable", "")
        with self.assertRaises(ValueError):
            webui._voice_endpoint_action(soren, "disable", "http://not-in-chain:1")

    def test_probe_records_results(self):
        soren = self._soren("http://down:1,http://up:1")

        def fake_get(url, timeout):
            if url.startswith("http://down"):
                raise speech.SpeechError("nope")
            return b'"0.25.2"'

        with mock.patch.object(speech, "_http_get_bytes", side_effect=fake_get):
            data = webui._get_voice_endpoints(soren, probe=True)
        rows = {r["url"]: r for r in data["endpoints"]}
        self.assertFalse(rows["http://down:1"]["probe"]["ok"])
        self.assertEqual(rows["http://down:1"]["status"], "backoff")
        self.assertTrue(rows["http://up:1"]["probe"]["ok"])


class TestRunWebuiUnsafeConfigGuard(unittest.TestCase):
    """issue #41: run_webui() の実効値 (CLI上書き後) に対する fail-closed ガード。

    config.load_global() は config ファイル由来の値のみ検証するため、
    --bind/--read-only という CLI 上書きが config.py の検証をすり抜けないことを
    ここで別途確認する。
    """

    def _soren(self, repo_root: Path) -> Path:
        soren = repo_root / "soren"
        (soren / "tmp/state").mkdir(parents=True)
        (soren / "eloop_lib.sh").write_text("# x\n")
        return soren

    def test_refuses_non_loopback_writable_without_token_via_cli_override(self):
        """config は安全 (既定 bind=127.0.0.1) でも --bind 0.0.0.0 上書きは拒否する。"""
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            self.assertEqual(g.webui.bind, "127.0.0.1")
            rc = webui.run_webui(g, bind="0.0.0.0", soren_root=str(soren))
            self.assertEqual(rc, 2)

    def test_refuses_non_loopback_writable_without_token_from_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            g.webui.bind = "0.0.0.0"
            rc = webui.run_webui(g, soren_root=str(soren))
            self.assertEqual(rc, 2)

    def test_allows_non_loopback_when_read_only_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            g.webui.bind = "0.0.0.0"
            # dry_run=True なので実際のソケット bind は発生しない。
            rc = webui.run_webui(g, soren_root=str(soren), read_only=True, dry_run=True)
            self.assertEqual(rc, 0)

    def test_allows_non_loopback_when_token_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            g.webui.bind = "0.0.0.0"
            g.webui.token = "supersecret123"
            rc = webui.run_webui(g, soren_root=str(soren), dry_run=True)
            self.assertEqual(rc, 0)

    def test_dry_run_warns_about_unsafe_combo_but_still_returns_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            g.webui.bind = "0.0.0.0"
            import io
            from contextlib import redirect_stdout

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = webui.run_webui(g, soren_root=str(soren), dry_run=True)
            self.assertEqual(rc, 0)
            self.assertIn("WARNING", buf.getvalue())

    def test_default_config_actually_starts_and_serves(self):
        """既定設定 (bind=127.0.0.1, token="", read_only=false) で実際に起動できること。"""
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            soren = self._soren(repo_root)
            g = _make_global(repo_root)
            self.assertEqual(g.webui.bind, "127.0.0.1")
            self.assertFalse(g.webui.read_only)
            self.assertEqual(g.webui.token, "")

            class BoundHandler(webui._Handler):
                pass

            BoundHandler.g = g
            BoundHandler.soren_root = soren
            BoundHandler.read_only = False
            BoundHandler.start_time = time.time()
            server = _tracking_server_class()(("127.0.0.1", 0), BoundHandler)
            th = threading.Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                import http.client

                port = server.server_address[1]
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/api/health")
                res = conn.getresponse()
                body = json.loads(res.read().decode("utf-8"))
                self.assertEqual(res.status, 200)
                self.assertTrue(body["ok"])
                conn.close()
            finally:
                # 応答後に書く handler を残したまま tmp を消さない (PR #2340)。
                _assert_no_stuck_handlers(self, _shutdown_test_server(server, th))


class TestCornerManualCapabilities(unittest.TestCase):
    def test_game_start_capability_requires_cli_and_preserves_stop(self):
        for game, adapter, allowed, reason in (
            ("nsnake", "cli", True, None),
            # #2024: hanjuku-hero starts through the common coordinator queue,
            # so the CLI-only rule no longer disables its Start button.
            ("hanjuku-hero", "retroarch", True, None),
            ("other-game", "retroarch", False, "non-cli-manual-unsupported"),
        ):
            with self.subTest(game=game), mock.patch(
                "docich.config.load_game", return_value=mock.Mock(adapter=adapter)
            ):
                row = mock.Mock(adapter="game", game=game)
                self.assertEqual(webui._corner_manual_capabilities(mock.Mock(), row), {
                    "manual_start": allowed, "manual_stop": True,
                    "manual_start_reason": reason,
                })

    def test_hanjuku_start_needs_a_readable_game_configuration(self):
        # 予約は coordinator が検証するが、ゲーム設定そのものが読めない場合は
        # 開始を出さない (既存の fail-closed を hanjuku でも維持する)。
        with mock.patch("docich.config.load_game", side_effect=ValueError("PRIVATE-CONFIG")):
            result = webui._corner_manual_capabilities(
                mock.Mock(), mock.Mock(adapter="game", game="hanjuku-hero"))
        self.assertEqual(result, {"manual_start": False, "manual_stop": True,
                                  "manual_start_reason": "game-configuration-unavailable"})
        self.assertNotIn("PRIVATE-CONFIG", json.dumps(result))

    def test_unknown_game_configuration_fails_closed_without_error_text(self):
        with mock.patch("docich.config.load_game", side_effect=ValueError("PRIVATE-CONFIG")):
            result = webui._corner_manual_capabilities(
                mock.Mock(), mock.Mock(adapter="game", game="unknown"))
        self.assertEqual(result, {"manual_start": False, "manual_stop": True,
                                  "manual_start_reason": "game-configuration-unavailable"})
        self.assertNotIn("PRIVATE-CONFIG", json.dumps(result))

    def test_other_runners_and_queued_corners_keep_both_controls(self):
        for adapter in ("nethack", "paper", "meriken", "weather", "tsuitate", "yoso", "doushi"):
            with self.subTest(adapter=adapter):
                result = webui._corner_manual_capabilities(
                    mock.Mock(), mock.Mock(adapter=adapter, game="test"))
                self.assertEqual(result, {"manual_start": True, "manual_stop": True,
                                          "manual_start_reason": None})


class TestSaveDropsUntouchedDefaults(unittest.TestCase):
    """Saving a panel must not pin unchanged config.sh defaults into .env."""

    def _drop(self, payload, entries):
        if shutil.which("node") is None:
            self.skipTest("JS 検証には node が必要 (CI runner には同梱)")
        source = "function dropUntouchedDefaults" + webui.INDEX_HTML.split(
            "function dropUntouchedDefaults", 1)[1].split("// end dropUntouchedDefaults", 1)[0]
        script = source + "\nprocess.stdout.write(JSON.stringify(dropUntouchedDefaults(" + \
            json.dumps(payload) + "," + json.dumps(entries) + ")));\n"
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                                timeout=_NODE_TEST_TIMEOUT)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_unchanged_default_keys_are_not_written(self):
        entries = {
            "PEAK_HOURS_AGENT_PREFERENCE": {"in_env": False, "value": "", "effective": "a:x,b:y", "default": "a:x,b:y"},
            "PEAK_HOURS_TZ": {"in_env": False, "value": "", "effective": "Asia/Tokyo", "default": "Asia/Tokyo"},
            "MODEL_IMPROVE_PEAK_LIST": {"in_env": False, "value": "", "effective": "", "default": ""},
        }
        out = self._drop({"PEAK_HOURS_AGENT_PREFERENCE": "a:x, b:y", "PEAK_HOURS_TZ": "Asia/Tokyo",
                          "MODEL_IMPROVE_PEAK_LIST": ""}, entries)
        self.assertEqual(out, {})

    def test_changed_values_and_env_keys_are_still_sent(self):
        entries = {
            "PEAK_HOURS_AGENT_PREFERENCE": {"in_env": False, "value": "", "effective": "a:x,b:y", "default": "a:x,b:y"},
            "PEAK_HOURS_TZ": {"in_env": True, "value": "UTC", "effective": "UTC", "default": "Asia/Tokyo"},
            "AI_COMMON_AGENTS": {"in_env": True, "value": "a:x", "effective": "a:x", "default": "a:x,b:y"},
        }
        payload = {"PEAK_HOURS_AGENT_PREFERENCE": "b:y,a:x",  # reordered: a real edit
                   "PEAK_HOURS_TZ": "UTC",                     # in .env: always sent
                   "AI_COMMON_AGENTS": "",                     # in .env: empty deletes the line
                   "UNKNOWN_KEY": "1"}                         # no entry: sent as before
        self.assertEqual(self._drop(payload, entries), payload)

    def test_every_config_put_goes_through_the_filter(self):
        html = webui.INDEX_HTML
        self.assertEqual(html.count("body:JSON.stringify({values:payload,expected_mtime"), 0)
        for name in ("saveChains", "saveBackoff", "savePeak", "saveStreamSettings"):
            body = html.split("async function " + name + "(", 1)[1].split("\nasync function ", 1)[0]
            self.assertIn("putChangedConfig(payload)", body, name)


class TestCornerReservationDisplay(unittest.TestCase):
    def _render(self, rotation, *, weather_status="completed", catalog=None,
                corners=None, selected="weather", select_after=None):
        if shutil.which("node") is None:
            self.skipTest("JS レンダリング検証には node が必要 (CI runner には同梱)")
        source = webui.INDEX_HTML.split("const ROT_STATUS_JA=", 1)[1].split(
            "async function cornerAction", 1)[0]
        data = {"rotation": rotation, "game_switch": {"phase": "ready", "active_game": "sorengame"},
                "catalog_status": "available", "catalog": catalog if catalog is not None else [
                    {"id": "weather", "game": "weather-view", "adapter": "weather",
                     "manual": True, "manual_mode": "queue", "enabled": True, "paused": False,
                     "duration_minutes": 1, "state_file": "weather_corner", "eligible": True}],
                "corners": corners if corners is not None else {
                    "weather_corner": {"present": True, "status": weather_status}}}
        script = '''
const elements={};
''' + "const selected=" + json.dumps(selected) + ''';
const document={getElementById(id){return elements[id]||(elements[id]={value:id==='corners-select'?selected:'',innerHTML:'',textContent:'',style:{},querySelectorAll(){return []}})}};
const esc=x=>String(x).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtTime=x=>x?String(x):'-';
''' + "const ROT_STATUS_JA=" + source + "\nrenderCorners(" + json.dumps(data) + ");\n" + (
            "document.getElementById('corners-select').value=" + json.dumps(select_after)
            + ";updateCornerButtons();\n" if select_after is not None else ""
        ) + '''
const out={};for(const id of ['corners-summary','corners-catalog','corners-advice','corners-hint','corners-start','corners-new-game','corners-resume-latest','corners-stop','corners-recover','corners-duration'])out[id]=elements[id];
process.stdout.write(JSON.stringify(out));
'''
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=_NODE_TEST_TIMEOUT)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_new_game_button_is_hanjuku_only_and_respects_start_gates(self):
        row = {"id": "hanjuku-hero", "game": "hanjuku-hero", "adapter": "game",
               "manual": True, "manual_start": True, "manual_mode": "queue",
               "enabled": True, "paused": False, "state_file": "retro_corner"}
        for rotation, disabled in (({"status": "ready"}, False),
                                   ({"status": "recovery_required", "latch": True}, True),
                                   ({"queued_manual": {"corner": "hanjuku-hero"}}, True)):
            with self.subTest(rotation=rotation):
                out = self._render(rotation, catalog=[row], selected=row["id"], corners={})
                self.assertEqual(out["corners-new-game"]["style"]["display"], "")
                self.assertEqual(out["corners-new-game"]["disabled"], disabled)
        out = self._render({"status": "ready"})
        self.assertEqual(out["corners-new-game"]["style"]["display"], "none")
        self.assertTrue(out["corners-new-game"]["disabled"])

    def test_hanjuku_queues_start_without_duration_and_keeps_stop(self):
        # #2024: 半熟英雄は分数を使わない queue 方式。開始は予約ボタンとして
        # 有効で、分数欄は無効、停止は従来どおり状態に応じて有効。
        row = {"id": "hanjuku-hero", "game": "hanjuku-hero", "adapter": "game",
               "manual": True, "manual_start": True, "manual_stop": True,
               "manual_start_reason": None, "manual_mode": "queue",
               "enabled": True, "paused": False, "state_file": "retro_corner"}
        for state, can_stop in (("completed", False), ("active", True), ("restoring", True)):
            with self.subTest(state=state):
                out = self._render({"status": "ready"}, catalog=[row], selected=row["id"],
                                   corners={"retro_corner": {"present": True,
                                            "status": state, "game": "hanjuku-hero"}})
                self.assertTrue(out["corners-duration"]["disabled"])
                self.assertEqual(out["corners-stop"]["disabled"], not can_stop)
                self.assertIn("ゲームオーバー", out["corners-hint"]["textContent"])
        # 予約が無く停止対象も無いときだけ開始できる
        out = self._render({"status": "ready"}, catalog=[row], selected=row["id"], corners={})
        self.assertFalse(out["corners-start"]["disabled"])
        self.assertEqual(out["corners-start"]["textContent"], "開始予約")
        # 予約済み・要復旧では開始できない
        out = self._render({"status": "ready", "queued_manual": {"corner": "hanjuku-hero"}},
                           catalog=[row], selected=row["id"], corners={})
        self.assertTrue(out["corners-start"]["disabled"])
        out = self._render({"status": "recovery_required", "latch": True}, catalog=[row],
                           selected=row["id"], corners={})
        self.assertTrue(out["corners-start"]["disabled"])
        self.assertIn("要復旧", out["corners-hint"]["textContent"])

    def test_selection_change_keeps_queue_rows_startable(self):
        catalog = [
            {"id": "hanjuku-hero", "game": "hanjuku-hero", "adapter": "game",
             "manual": True, "manual_start": True, "manual_stop": True,
             "manual_start_reason": None, "manual_mode": "queue",
             "enabled": True, "paused": False, "state_file": "retro_corner"},
            {"id": "nsnake", "game": "nsnake", "adapter": "game", "manual": True,
             "manual_start": True, "manual_mode": "runner",
             "enabled": True, "paused": False, "state_file": "retro_corner"},
        ]
        for selected, changed in (("hanjuku-hero", "nsnake"), ("nsnake", "hanjuku-hero")):
            with self.subTest(selected=selected):
                out = self._render({"status": "ready"}, catalog=catalog, corners={},
                                   selected=selected, select_after=changed)
                self.assertFalse(out["corners-start"]["disabled"])
                # queue 方式の半熟英雄だけ分数欄が無効
                self.assertEqual(out["corners-duration"]["disabled"], changed == "hanjuku-hero")

    def test_explicit_stop_capability_is_independent_of_start(self):
        row = {"id": "nsnake", "game": "nsnake", "adapter": "game", "manual": True,
               "manual_start": True, "manual_stop": False, "state_file": "retro_corner"}
        out = self._render({"status": "ready"}, catalog=[row], selected="nsnake",
                           corners={"retro_corner": {"present": True, "status": "active",
                                                      "game": "nsnake"}})
        self.assertTrue(out["corners-stop"]["disabled"])

    def test_queued_weather_and_blocking_owner_are_visible_while_switch_is_ready(self):
        out = self._render({"status": "waiting", "reason": "manual-request-needs-resume-or-recovery",
                            "queued_manual": {"corner": "weather"}, "pending": None,
                            "manual_pending": {"corner": "hanjuku-hero", "owner": "missing", "status": "unknown"}})
        self.assertIn("開始予約済み", out["corners-catalog"]["innerHTML"])
        summary = out["corners-summary"]["innerHTML"]
        self.assertIn("開始を待たせている手動要求", summary)
        self.assertIn("hanjuku-hero（不明・所有者の記録なし）", summary)
        self.assertIn("未精算の手動要求があり開始待ち", summary)
        self.assertIn("起動完了ではありません", out["corners-advice"]["textContent"])
        self.assertTrue(out["corners-start"]["disabled"])
        self.assertTrue(out["corners-stop"]["disabled"])
        self.assertTrue(out["corners-recover"]["disabled"])
        self.assertTrue(out["corners-duration"]["disabled"])

    def test_scheduled_manual_reservation_shows_trigger_and_due_state(self):
        waiting = self._render({
            "status": "waiting", "reason": "scheduled-manual-not-due",
            "queued_manual": {
                "corner": "weather", "scheduled": True,
                "trigger_at": 2000000000, "due": False,
                "blocked_reason": "scheduled-manual-not-due",
            },
            "pending": None,
        })
        self.assertIn("予定", waiting["corners-summary"]["innerHTML"])
        self.assertIn("時刻予約", waiting["corners-catalog"]["innerHTML"])

        due = self._render({
            "status": "waiting",
            "queued_manual": {
                "corner": "weather", "scheduled": True,
                "trigger_at": 100, "due": True,
                "blocked_reason": "waiting-for-slot",
            },
            "pending": None,
        })
        self.assertIn("時刻到達済み", due["corners-summary"]["innerHTML"])
        self.assertIn("時刻到達・空き待ち", due["corners-catalog"]["innerHTML"])

    def test_selected_and_dispatched_are_distinct_from_ready_and_queued(self):
        for phase, label in (("selected", "選択済み"), ("dispatched", "起動要求済み")):
            with self.subTest(phase=phase):
                out = self._render({"status": "running", "pending": {"corner": "weather", "phase": phase}})
                self.assertIn(label, out["corners-catalog"]["innerHTML"])
                self.assertNotIn("開始予約済み", out["corners-catalog"]["innerHTML"])
        out = self._render({"status": "ready", "pending": None, "queued_manual": None})
        self.assertNotIn("開始予約済み", out["corners-catalog"]["innerHTML"])
        self.assertNotIn("起動要求済み", out["corners-catalog"]["innerHTML"])

    def test_matched_failed_owner_and_existing_latch_guard_remain_visible(self):
        out = self._render({"status": "recovery_required", "latch": True, "can_recover": True,
                            "manual_pending": {"corner": "paper", "owner": "matched", "status": "failed"}})
        self.assertIn("paper（失敗・所有者一致）", out["corners-summary"]["innerHTML"])
        self.assertTrue(out["corners-start"]["disabled"])
        self.assertFalse(out["corners-recover"]["disabled"])


class TestPredictionWorkerDisplay(unittest.TestCase):
    def _display(self, row, prediction):
        if shutil.which("node") is None:
            self.skipTest("JS レンダリング検証には node が必要 (CI runner には同梱)")
        html = webui.INDEX_HTML
        start_marker = "// prediction-worker-display:start"
        end_marker = "// prediction-worker-display:end"
        self.assertIn(start_marker, html)
        self.assertIn(end_marker, html)
        source = html.split(start_marker, 1)[1].split(end_marker, 1)[0]
        script = source + "\nconst out=predictionWorkerDisplay(" + json.dumps(row, ensure_ascii=False) + "," + json.dumps(prediction, ensure_ascii=False) + "); process.stdout.write(JSON.stringify(out));"
        completed = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=_NODE_TEST_TIMEOUT, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def test_paused_state_has_priority(self):
        state = self._display({"alive": False, "paused": True}, {"enabled": False})
        self.assertEqual(state["text"], "停止中 (paused)")

    def test_feature_off_is_explicit(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": False, "configured": True})
        self.assertEqual(state["text"], "稼働中・機能OFF")

    def test_missing_configuration_is_explicit(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": False, "error": "missing_token"})
        self.assertEqual(state["text"], "稼働中・設定不備")

    def test_auth_failure_is_explicit(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": True, "error": "Unauthorized", "retry": {"create": {"active": True, "http_code": "401", "remaining": 900}}})
        self.assertEqual(state["text"], "稼働中・認証不良")

    def test_create_retry_shows_remaining_time(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": True, "retry": {"create": {"active": True, "http_code": "429", "remaining": 125}}, "remote": [], "local": None, "accumulated": {"count": 4}})
        self.assertEqual(state["text"], "稼働中・create retry中")
        self.assertIn("2分5秒", state["detail"])

    def test_active_prediction_is_explicit(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": True, "retry": {"create": None}, "remote": [{"status": "ACTIVE"}], "local": None, "accumulated": {"count": 2}})
        self.assertEqual(state["text"], "稼働中・予想実施中")

    def test_mid_cycle_without_prediction_waits_for_next_cycle(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": True, "retry": {"create": None}, "remote": [], "local": None, "accumulated": {"count": 4}})
        self.assertEqual(state["text"], "稼働中・次サイクル待ち")
        self.assertIn("蓄積 4ゲーム", state["detail"])

    def test_cycle_start_without_prediction_waits_for_create_tick(self):
        state = self._display({"alive": True, "paused": False}, {"enabled": True, "configured": True, "retry": {"create": None}, "remote": [], "local": None, "accumulated": {"count": 0}})
        self.assertEqual(state["text"], "稼働中・予想開始待ち")
