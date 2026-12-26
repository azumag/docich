"""Contract and regression tests for ADR 0006 PR 11 (audio scripts & worker migration)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest


DOCICH_ROOT = Path(__file__).resolve().parent.parent
AUDIO_SCRIPTS_DIR = DOCICH_ROOT / "scripts" / "audio"
LIB_DIR = DOCICH_ROOT / "lib"

MIGRATED_SHELL_SCRIPTS = [
    AUDIO_SCRIPTS_DIR / "say_enqueue.sh",
    AUDIO_SCRIPTS_DIR / "audio_worker.sh",
    AUDIO_SCRIPTS_DIR / "voicevox_tts.sh",
    AUDIO_SCRIPTS_DIR / "google_tts.sh",
    AUDIO_SCRIPTS_DIR / "coeiroink_tts.sh",
    AUDIO_SCRIPTS_DIR / "english_tts.sh",
    AUDIO_SCRIPTS_DIR / "bilingual_comment_tts.sh",
    AUDIO_SCRIPTS_DIR / "enqueue_audio_trigger.sh",
    LIB_DIR / "closed_captions.sh",
    LIB_DIR / "poll_wait.sh",
]
MIGRATED_PYTHON_FILES = [
    LIB_DIR / "normalize_speech_text.py",
    DOCICH_ROOT / "src" / "docich" / "captions.py",
    DOCICH_ROOT / "src" / "docich" / "runtime_audio_fence.py",
]


def write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def make_fake_bin(base: Path) -> Path:
    """Install offline stand-ins for every external audio command the scripts may pick."""
    fake_bin = base / "fake-bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    player = """#!/usr/bin/env bash
if [ -n "${FAKE_PLAY_LOG:-}" ]; then
  printf '%s %s\\n' "$(basename "$0")" "$*" >> "$FAKE_PLAY_LOG"
fi
if [ -n "${FAKE_SPEAKING_SNAPSHOT:-}" ] && [ -n "${SPEAKING_STATE_FILE:-}" ] && [ -f "${SPEAKING_STATE_FILE}" ]; then
  cp "$SPEAKING_STATE_FILE" "$FAKE_SPEAKING_SNAPSHOT" 2>/dev/null || true
fi
exit 0
"""
    for tool in ("paplay", "afplay", "ffplay", "say"):
        write_executable(fake_bin / tool, player)

    write_executable(
        fake_bin / "flite",
        """#!/usr/bin/env bash
if [ "${1:-}" = "-lv" ]; then
  printf 'slt awb rms\\n'
  exit 0
fi
out=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$out" ] && printf 'fake flite wav\\n' > "$out"
exit 0
""",
    )
    write_executable(
        fake_bin / "ffmpeg",
        """#!/usr/bin/env bash
out=""
input=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "-i" ]; then input="$arg"; fi
  prev="$arg"
  out="$arg"
done
# The final positional argument is the output for the simple transcode/concat use here.
if [ -n "$out" ]; then
  mkdir -p "$(dirname "$out")" 2>/dev/null || true
  if [ -n "$input" ] && [ -f "$input" ]; then
    cp "$input" "$out" 2>/dev/null || printf 'fake ffmpeg wav\\n' > "$out"
  else
    printf 'fake ffmpeg wav\\n' > "$out"
  fi
fi
exit 0
""",
    )
    write_executable(fake_bin / "ffprobe", "#!/usr/bin/env bash\nexit 1\n")
    write_executable(fake_bin / "pactl", "#!/usr/bin/env bash\nexit 1\n")
    write_executable(fake_bin / "pgrep", "#!/usr/bin/env bash\nexit 1\n")
    return fake_bin


def env_with_fake_bin(fake_bin: Path, **extra: str) -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '/usr/bin:/bin')}"
    env.update(extra)
    return env


def extract_shell_function(name: str) -> str:
    lines = (AUDIO_SCRIPTS_DIR / "say_enqueue.sh").read_text(encoding="utf-8").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{name}() {{"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}\n")
    return "".join(lines[start : end + 1])


class TestPr11AudioWorkerMigration(unittest.TestCase):
    maxDiff = None

    def test_all_migrated_files_pass_syntax_checks_and_controller_duplicate_is_removed(self) -> None:
        for script in MIGRATED_SHELL_SCRIPTS:
            with self.subTest(script=str(script.relative_to(DOCICH_ROOT))):
                self.assertTrue(script.is_file(), f"missing migrated script: {script}")
                self.assertTrue(os.access(script, os.X_OK), f"not executable: {script}")
                res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0, res.stderr)

        self.assertFalse((LIB_DIR / "closed_captions.py").exists())
        shell_source = (LIB_DIR / "closed_captions.sh").read_text(encoding="utf-8")
        self.assertNotIn("closed_captions.py", shell_source)
        self.assertIn("src/docich/captions.py", shell_source)

        with tempfile.TemporaryDirectory() as cache:
            env = os.environ.copy()
            env["PYTHONPYCACHEPREFIX"] = cache
            res = subprocess.run(
                ["python3", "-m", "py_compile", *[str(path) for path in MIGRATED_PYTHON_FILES]],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_closed_captions_resolves_canonical_controller_even_with_wrong_docich_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            soren_root = Path(tmp) / "soren"
            soren_root.mkdir()
            cmd = (
                f'source "{LIB_DIR / "closed_captions.sh"}" && '
                'docich_cc_init tok1 "$SOREN_ROOT/tmp/line.txt" && '
                'printf "%s\\n" "$DOCICH_CC_CONTROLLER"'
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "DOCICH_ROOT": str(Path(tmp) / "wrong-docich"),
                "SOREN_ROOT": str(soren_root),
            }
            res = subprocess.run(["bash", "-c", cmd], cwd=soren_root, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(Path(res.stdout.strip()).resolve(), (DOCICH_ROOT / "src/docich/captions.py").resolve())

    def test_closed_captions_canonical_cli_plan_runs_offline_with_fixture_and_unix_socket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            chunks = base / "chunks.txt"
            chunks.write_text("こんにちは。\n次の文です。\n", encoding="utf-8")
            translations = base / "translations.json"
            translations.write_text(json.dumps(["Hello.", "Next sentence."], ensure_ascii=False), encoding="utf-8")
            output = base / "plan.json"
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            socket_path = str(base / "ffmpeg-cc.sock")
            try:
                sock.bind(socket_path)
                env = os.environ.copy()
                env["DOCICH_CC_TRANSLATIONS_FILE"] = str(translations)
                env["DOCICH_CC_SOCKET"] = socket_path
                res = subprocess.run(
                    [
                        "python3",
                        str(DOCICH_ROOT / "src/docich/captions.py"),
                        "plan",
                        "--chunks-file",
                        str(chunks),
                        "--execution-id",
                        "pr11-test",
                        "--output",
                        str(output),
                        "--translations-file",
                        str(translations),
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                payload = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(payload["executionId"], "pr11-test")
                self.assertEqual(len(payload["chunks"]), 2)
                self.assertEqual(payload["chunks"][0]["enText"], "Hello.")
                self.assertTrue(Path(socket_path).exists())

                wrapper_content = base / "wrapper-content.txt"
                wrapper_content.write_text("unused\n", encoding="utf-8")
                shell_cmd = (
                    f'source "{LIB_DIR / "closed_captions.sh"}"; '
                    'DOCICH_CC_ENABLED=1 IS_LINUX=1 USE_VOICEVOX=1 WAV_MODE=false RENDER_ONLY=false; '
                    f'DOCICH_CC_SOCKET="{socket_path}" DOCICH_CC_TRANSLATIONS_FILE="{translations}"; '
                    'export DOCICH_CC_ENABLED IS_LINUX USE_VOICEVOX WAV_MODE RENDER_ONLY DOCICH_CC_SOCKET DOCICH_CC_TRANSLATIONS_FILE; '
                    f'docich_cc_init shell-plan "{wrapper_content}"; '
                    'docich_cc_start_plan "こんにちは。" "次の文です。" && docich_cc_wait_plan'
                )
                shell_res = subprocess.run(
                    ["bash", "-c", shell_cmd],
                    cwd=base,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(shell_res.returncode, 0, shell_res.stderr)
                wrapper_plan = json.loads((base / "wrapper-content_cc_plan.json").read_text(encoding="utf-8"))
                self.assertEqual(wrapper_plan["executionId"], "say-shell-plan")
                self.assertEqual(len(wrapper_plan["chunks"]), 2)
            finally:
                sock.close()

    def test_closed_captions_fail_open_keeps_audio_path_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            missing = base / "missing-controller.py"
            missing_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            missing_socket_path = str(base / "missing-cc.sock")
            try:
                missing_sock.bind(missing_socket_path)
                cmd = (
                    f'source "{LIB_DIR / "closed_captions.sh"}"; '
                    'DOCICH_CC_ENABLED=1 IS_LINUX=1 USE_VOICEVOX=1 WAV_MODE=false RENDER_ONLY=false; '
                    f'DOCICH_CC_SOCKET="{missing_socket_path}" DOCICH_CC_CONTROLLER="{missing}"; '
                    'export DOCICH_CC_ENABLED IS_LINUX USE_VOICEVOX WAV_MODE RENDER_ONLY DOCICH_CC_SOCKET DOCICH_CC_CONTROLLER; '
                    'docich_cc_init tok missing.txt; '
                    'if ! docich_cc_start_plan "日本語"; then echo audio-continues; fi'
                )
                res = subprocess.run(["bash", "-c", cmd], cwd=base, capture_output=True, text=True, timeout=5, check=False)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("audio-continues", res.stdout)
            finally:
                missing_sock.close()

            bad_fixture = base / "bad-translations.json"
            bad_fixture.write_text('{"not":"an array"}', encoding="utf-8")
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            socket_path = str(base / "cc.sock")
            try:
                sock.bind(socket_path)
                cmd = (
                    f'source "{LIB_DIR / "closed_captions.sh"}"; '
                    'DOCICH_CC_ENABLED=1 IS_LINUX=1 USE_VOICEVOX=1 WAV_MODE=false RENDER_ONLY=false; '
                    f'DOCICH_CC_SOCKET="{socket_path}" DOCICH_CC_TRANSLATIONS_FILE="{bad_fixture}"; '
                    'export DOCICH_CC_ENABLED IS_LINUX USE_VOICEVOX WAV_MODE RENDER_ONLY DOCICH_CC_SOCKET DOCICH_CC_TRANSLATIONS_FILE; '
                    'docich_cc_init tok content.txt; '
                    'docich_cc_start_plan "日本語"; '
                    'if ! docich_cc_wait_plan; then echo plan-failed-audio-continues; fi'
                )
                res = subprocess.run(["bash", "-c", cmd], cwd=base, capture_output=True, text=True, timeout=5, check=False)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertIn("plan-failed-audio-continues", res.stdout)
            finally:
                sock.close()

    def test_voicevox_tts_reads_env_and_word_replace_from_soren_root_without_chdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller_cwd = base / "caller"
            (soren_root / "config").mkdir(parents=True)
            caller_cwd.mkdir()
            (soren_root / ".env").write_text("VOICEVOX_URL=http://soren-root.invalid:50021\n", encoding="utf-8")
            word_replace = soren_root / "config" / "voicevox_word_replace.txt"
            word_replace.write_text("docich=どち\n", encoding="utf-8")
            capture = base / "docich-env.json"
            docich_bin = base / "fake-docich"
            write_executable(
                docich_bin,
                f"""#!/usr/bin/env python3
import json, os, sys
out = ''
args = sys.argv[1:]
for i, arg in enumerate(args):
    if arg == '-o' and i + 1 < len(args):
        out = args[i + 1]
if out:
    with open(out, 'wb') as f:
        f.write(b'fake wav')
with open({str(capture)!r}, 'w', encoding='utf-8') as f:
    json.dump({{
        'word_replace': os.environ.get('VOICEVOX_WORD_REPLACE_FILE', ''),
        'voicevox_url': os.environ.get('VOICEVOX_URL', ''),
        'cwd': os.getcwd(),
    }}, f)
""",
            )
            input_file = caller_cwd / "input.txt"
            input_file.write_text("テスト\n", encoding="utf-8")
            fake_bin = make_fake_bin(base)
            env = env_with_fake_bin(
                fake_bin,
                DOCICH_BIN=str(docich_bin),
                SOREN_ROOT=str(soren_root),
            )
            env.pop("VOICEVOX_URL", None)
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "voicevox_tts.sh"), "-o", "out.wav", "-f", "input.txt"],
                cwd=caller_cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((caller_cwd / "out.wav").is_file(), "relative -o must stay caller-cwd based")
            data = json.loads(capture.read_text(encoding="utf-8"))
            self.assertEqual(Path(data["word_replace"]).resolve(), word_replace.resolve())
            self.assertEqual(data["voicevox_url"], "http://soren-root.invalid:50021")
            self.assertEqual(Path(data["cwd"]).resolve(), caller_cwd.resolve())

    def test_english_tts_resolves_relative_input_and_output_under_soren_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller_cwd = base / "caller"
            soren_root.mkdir()
            caller_cwd.mkdir()
            (soren_root / "input.txt").write_text("hello offline\n", encoding="utf-8")
            fake_bin = make_fake_bin(base)
            env = env_with_fake_bin(fake_bin, SOREN_ROOT=str(soren_root))
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "english_tts.sh"), "-o", "audio/out.wav", "-f", "input.txt"],
                cwd=caller_cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((soren_root / "audio" / "out.wav").is_file())
            self.assertFalse((caller_cwd / "audio" / "out.wav").exists())

    def test_bilingual_comment_tts_uses_docich_helper_and_colocated_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller_cwd = base / "caller"
            docich_root = base / "docich"
            (soren_root / "tmp").mkdir(parents=True)
            caller_cwd.mkdir()
            for name in ("bilingual_comment_tts.sh", "english_tts.sh", "say_enqueue.sh"):
                target = docich_root / "scripts" / "audio" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(AUDIO_SCRIPTS_DIR / name, target)
            helper = docich_root / "src" / "docich" / "comment" / "bilingual.py"
            helper.parent.mkdir(parents=True, exist_ok=True)
            helper.write_text(
                "import pathlib, sys\n"
                "root = pathlib.Path.cwd()\n"
                "(root / 'tmp' / 'helper-used.txt').write_text(str(pathlib.Path(__file__).resolve()), encoding='utf-8')\n"
                "outdir = pathlib.Path(sys.argv[3])\n"
                "text = outdir / 'segment_en.txt'\n"
                "text.write_text('hello\\n', encoding='utf-8')\n"
                "print(f'en\\t{text}')\n",
                encoding="utf-8",
            )
            metadata = base / "metadata.json"
            metadata.write_text('{"segments":["ignored by fixture"]}', encoding="utf-8")
            fake_bin = make_fake_bin(base)
            env = env_with_fake_bin(fake_bin, SOREN_ROOT=str(soren_root))
            res = subprocess.run(
                [str(docich_root / "scripts" / "audio" / "bilingual_comment_tts.sh"), "-o", "out.wav", str(metadata), "120"],
                cwd=caller_cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(
                Path((soren_root / "tmp" / "helper-used.txt").read_text(encoding="utf-8")).resolve(),
                helper.resolve(),
            )
            self.assertTrue((soren_root / "out.wav").is_file(), "output is relative to SOREN_ROOT after the script cd")

    def test_enqueue_audio_trigger_writes_in_soren_root_and_defaults_to_pwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            fallback_cwd = base / "fallback"
            caller = base / "caller"
            soren_root.mkdir()
            fallback_cwd.mkdir()
            caller.mkdir()
            env = os.environ.copy()
            env["SOREN_ROOT"] = str(soren_root)
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "enqueue_audio_trigger.sh"), "news"],
                cwd=caller,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(len(list((soren_root / "tmp" / ".manual_audio_triggers").glob("*_news_*.cmd"))), 1)
            self.assertFalse((caller / "tmp").exists())

            env = os.environ.copy()
            env.pop("SOREN_ROOT", None)
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "enqueue_audio_trigger.sh"), "weather"],
                cwd=fallback_cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(len(list((fallback_cwd / "tmp" / ".manual_audio_triggers").glob("*_weather_*.cmd"))), 1)

    def run_say_wav(self, soren_root: Path, content: Path, fake_bin: Path, caller: Path, extra_env: dict[str, str] | None = None):
        env = {
            "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(soren_root),
            "DOCICH_ROOT": str(DOCICH_ROOT),
            "SOREN_ROOT": str(soren_root),
            "SOREN_OBS_PLATFORM": "linux",
            "SPEAKING_GRACE_SEC": "0",
            "TWITCH_SNOOZE_POLL_SEC": "0",
            "USE_VOICEVOX": "0",
            "USE_GOOGLE_TTS": "0",
            "USE_COEIROINK": "0",
            "SAY_RETRY_MAX": "0",
            "SAY_RETRY_SLEEP_SEC": "1",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(AUDIO_SCRIPTS_DIR / "say_enqueue.sh"), "--wav", str(content), "120", "0"],
            cwd=caller,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def test_say_enqueue_wav_full_run_uses_soren_queue_and_clears_speaking_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller = base / "caller"
            soren_root.mkdir()
            caller.mkdir()
            fake_bin = make_fake_bin(base)
            wav = base / "sample.wav"
            wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt fake")
            speaking_file = soren_root / "tmp" / "state" / "speaking.json"
            snapshot = base / "speaking-during-play.json"
            play_log = base / "play.log"
            res = self.run_say_wav(
                soren_root,
                wav,
                fake_bin,
                caller,
                {
                    "FAKE_PLAY_LOG": str(play_log),
                    "FAKE_SPEAKING_SNAPSHOT": str(snapshot),
                    "SPEAKING_STATE_FILE": str(speaking_file),
                },
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertTrue(play_log.is_file(), "fake Linux player was not invoked")
            self.assertIn("paplay", play_log.read_text(encoding="utf-8"))
            self.assertTrue(snapshot.is_file(), "speaking state was not visible during playback")
            state = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertTrue(state["speaking"])
            self.assertFalse(speaking_file.exists(), "speaking state must be removed after playback")
            self.assertTrue((soren_root / "tmp" / ".say_queue" / "played.log").is_file())
            self.assertIn(" played ", (soren_root / "tmp" / ".say_queue" / "played.log").read_text(encoding="utf-8"))
            self.assertFalse((caller / "tmp").exists(), "queue files must stay under SOREN_ROOT")

    def test_speaking_leave_removes_only_matching_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            state_file = base / "speaking.json"
            fake_bin = make_fake_bin(base)
            functions = extract_shell_function("_speaking_enter") + "\n" + extract_shell_function("_speaking_leave")
            harness = base / "speaking-harness.sh"
            write_executable(
                harness,
                "#!/usr/bin/env bash\nset -u\n"
                f"SPEAKING_STATE_FILE={str(state_file)!r}\nSPEAKING_GRACE_SEC=0\nTWITCH_SNOOZE_POLL_SEC=0\n"
                + functions
                + "\nMY_TOKEN=token-a\n_speaking_enter test\n"
                + "python3 - \"$SPEAKING_STATE_FILE\" <<'PY'\n"
                + "import json, sys\np=sys.argv[1]\ndata=json.load(open(p))\ndata['token']='token-b'\nopen(p,'w').write(json.dumps(data))\nPY\n"
                + "MY_TOKEN=token-a\nSPEAKING_ENTERED=1\n_speaking_leave\n[ -f \"$SPEAKING_STATE_FILE\" ] || { echo 'mismatched token removed state' >&2; exit 1; }\n"
                + "MY_TOKEN=token-b\nSPEAKING_ENTERED=1\n_speaking_leave\n[ ! -e \"$SPEAKING_STATE_FILE\" ] || { echo 'matching token did not remove state' >&2; exit 1; }\n",
            )
            env = env_with_fake_bin(fake_bin)
            res = subprocess.run([str(harness)], cwd=base, env=env, capture_output=True, text=True, timeout=5, check=False)
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")

    def test_hanjuku_fence_rejects_before_player_and_function_returns_75(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller = base / "caller"
            soren_root.mkdir()
            caller.mkdir()
            fake_bin = make_fake_bin(base)
            content = base / "comment_1_hanjuku_commentary.txt"
            content.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt fake")
            play_log = base / "play.log"
            res = self.run_say_wav(
                soren_root,
                content,
                fake_bin,
                caller,
                {
                    "FAKE_PLAY_LOG": str(play_log),
                    "SOREN_ACTIVE_GAME_CONTEXT_FILE": str(base / "missing_game_switch.json"),
                },
            )
            self.assertEqual(res.returncode, 1, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertFalse(play_log.exists(), "player must not start when the runtime fence rejects")
            played_log = (soren_root / "tmp" / ".say_queue" / "played.log").read_text(encoding="utf-8")
            self.assertIn("skipped_hanjuku_fence", played_log)
            self.assertFalse((soren_root / "tmp" / ".say_queue" / ".lock").exists(), "playback lock must be released")

            function_source = extract_shell_function("_hanjuku_audio_allowed")
            harness = (
                f"CONTENT_FILE={str(content)!r}\n"
                f"_SAY_DOCICH_ROOT={str(DOCICH_ROOT)!r}\n"
                f"DOCICH_ROOT={str(DOCICH_ROOT)!r}\n"
                f"SOREN_ACTIVE_GAME_CONTEXT_FILE={str(base / 'missing_game_switch.json')!r}\n"
                + function_source
                + "\n_hanjuku_audio_allowed\n"
            )
            unit = subprocess.run(["bash", "-c", harness], cwd=base, capture_output=True, text=True, timeout=5, check=False)
            self.assertEqual(unit.returncode, 75, f"stdout={unit.stdout}\nstderr={unit.stderr}")

    def _play_live_commentary(self, base: Path, during_playback: str) -> tuple[subprocess.CompletedProcess[str], str]:
        """Play one live speedrun line; the fake player runs ``during_playback``."""
        soren_root, caller, state = base / "soren", base / "caller", base / "state"
        identity = {
            "game": "hanjuku-speedrun", "runtime_id": "g1-abcdef12",
            "generation": 1, "lease_id": "lease-1",
        }
        run_file = state / "runtimes" / "g1-abcdef12" / "hanjuku_run.json"
        for directory in (soren_root, caller, state / "locks", run_file.parent):
            directory.mkdir(parents=True)
        (state / "locks" / "game-switch.lock").touch()
        canonical = state / "game_switch.json"
        canonical.write_text(json.dumps({"phase": "ready", "active": identity}), encoding="utf-8")
        run_file.write_text(json.dumps({**identity, "playing": True}), encoding="utf-8")
        content = base / "comment_1_hanjuku_commentary.txt"
        content.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt fake")
        sidecar = base / "comment_1_hanjuku_commentary.runtime_fence.json"
        sidecar.write_text(json.dumps({**identity, "expires_at": time.time() + 60}), encoding="utf-8")
        fake_bin = make_fake_bin(base)
        play_log = base / "play.log"
        write_executable(
            fake_bin / "paplay",
            f"#!/usr/bin/env bash\necho started >> {str(play_log)!r}\n{during_playback}\n",
        )
        res = self.run_say_wav(
            soren_root, content, fake_bin, caller,
            {
                "SOREN_ACTIVE_GAME_CONTEXT_FILE": str(canonical),
                "FENCE_SIDECAR": str(sidecar),
                "RUN_FILE": str(run_file),
            },
        )
        self.assertTrue(play_log.is_file(), f"player did not start: {res.stdout}\n{res.stderr}")
        return res, (soren_root / "tmp" / ".say_queue" / "played.log").read_text(encoding="utf-8")

    def test_commentary_whose_deadline_passes_while_speaking_is_recorded_as_played(self) -> None:
        # 2026-12-24: fully spoken speedrun lines were logged as discarded.
        with tempfile.TemporaryDirectory() as tmp:
            res, played_log = self._play_live_commentary(
                Path(tmp),
                """sed -i.bak 's/"expires_at": [0-9.]*/"expires_at": 1/' "$FENCE_SIDECAR"\nexit 0""",
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertIn(" played ", played_log)
            self.assertNotIn("skipped_hanjuku_fence", played_log)

    def test_commentary_cut_by_the_end_of_its_run_is_still_recorded_as_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res, played_log = self._play_live_commentary(
                Path(tmp),
                """sed -i.bak 's/"playing": true/"playing": false/' "$RUN_FILE"\nexec sleep 30""",
            )
            self.assertEqual(res.returncode, 1, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertIn("skipped_hanjuku_fence", played_log)
            self.assertNotIn(" played ", played_log)

    def test_audio_worker_runs_queue_loop_in_soren_root_and_stops_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller = base / "caller"
            (soren_root / "tmp" / "state").mkdir(parents=True)
            caller.mkdir()
            marker = soren_root / "tmp" / "worker_ran.txt"
            (soren_root / "eloop_lib.sh").write_text(
                "_play_comment_queue() {\n"
                f'  printf "played\\n" >> "{marker}"\n'
                "  touch tmp/stop\n"
                "}\n",
                encoding="utf-8",
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "DOCICH_ROOT": str(DOCICH_ROOT),
                "SOREN_ROOT": str(soren_root),
                "AUDIO_WORKER_INTERVAL": "1",
                "WORKER_PID_HEARTBEAT_INTERVAL": "1",
            }
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "audio_worker.sh")],
                cwd=caller,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertEqual(marker.read_text(encoding="utf-8").strip(), "played")
            self.assertFalse((soren_root / "tmp" / "state" / "audio_worker.pid").exists())
            self.assertFalse((caller / "tmp").exists())

    def test_audio_worker_is_fail_closed_when_eloop_lib_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            caller = base / "caller"
            soren_root.mkdir()
            caller.mkdir()
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "DOCICH_ROOT": str(DOCICH_ROOT),
                "SOREN_ROOT": str(soren_root),
            }
            res = subprocess.run(
                [str(AUDIO_SCRIPTS_DIR / "audio_worker.sh")],
                cwd=caller,
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 78, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertIn("eloop_lib.sh", res.stderr)
            self.assertFalse((soren_root / "tmp" / "state" / "audio_worker.pid").exists())

    def test_normalize_speech_text_works_standalone_and_loads_soren_country_names(self) -> None:
        script = LIB_DIR / "normalize_speech_text.py"
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            (soren_root / "lib").mkdir(parents=True)

            # 1. Standalone lowercase without country_names.py (stdin)
            res = subprocess.run(
                [sys.executable, str(script)],
                input="Hello T15 WORLD\n",
                cwd=base,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SOREN_ROOT": str(soren_root)},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout, "hello t15 world\n")

            # 2. --country-names without country_names.py fails closed
            missing_res = subprocess.run(
                [sys.executable, str(script), "--country-names"],
                input="T15\n",
                cwd=base,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SOREN_ROOT": str(soren_root)},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertNotEqual(missing_res.returncode, 0)

            # 3. --country-names with SOREN_ROOT/lib/country_names.py replaces in-place
            (soren_root / "lib" / "country_names.py").write_text(
                "COUNTRY_NAMES = {15: 'ロシア'}\n",
                encoding="utf-8",
            )
            target = base / "line.txt"
            target.write_text("NEXT T15 GO\n", encoding="utf-8")
            file_res = subprocess.run(
                [sys.executable, str(script), "--country-names", str(target)],
                cwd=base,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SOREN_ROOT": str(soren_root)},
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            self.assertEqual(file_res.returncode, 0, file_res.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), "next ロシア go\n")

    def test_say_enqueue_ignores_stale_docich_root_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            soren_root = base / "soren"
            soren_root.mkdir()
            caller = base / "caller"
            caller.mkdir()
            fake_bin = make_fake_bin(base)
            wav = base / "sample.wav"
            wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt fake")
            play_log = base / "play.log"
            res = self.run_say_wav(
                soren_root,
                wav,
                fake_bin,
                caller,
                {
                    "DOCICH_ROOT": str(base / "stale-docich-root"),
                    "FAKE_PLAY_LOG": str(play_log),
                },
            )
            self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertTrue(play_log.is_file(), "say_enqueue should use its own canonical root even with stale DOCICH_ROOT")


if __name__ == "__main__":
    unittest.main()
