import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audio" / "voicevox_sing.sh"


class VoicevoxSingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.stub_dir = self.root / "bin"
        self.stub_dir.mkdir()
        self.log = self.root / "curl-log.jsonl"
        self.curl = self.stub_dir / "curl"
        self.curl.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "args=sys.argv[1:]\n"
            "log=os.environ.get('MOCK_CURL_LOG')\n"
            "if log:\n"
            "    with open(log,'a',encoding='utf-8') as fh: fh.write(json.dumps(args)+'\\n')\n"
            "url=next((a for a in args if a.startswith('http')), '')\n"
            "if url.endswith('/singers'):\n"
            "    print(json.dumps([{'name':'Singer','styles':[{'id':3016,'name':'main','type':'frame_decode'},{'id':6000,'name':'sing','type':'sing'}]}]))\n"
            "    raise SystemExit(0)\n"
            "control=os.environ.get('MOCK_CURL_CONTROL_DIR','')\n"
            "if 'sing_frame_audio_query' in url:\n"
            "    body=args[args.index('-d')+1] if '-d' in args else sys.stdin.read()\n"
            "    pathlib.Path(control,'query.json').write_text(body,encoding='utf-8')\n"
            "    pathlib.Path(control,'query.url').write_text(url,encoding='utf-8')\n"
            "    print(json.dumps({'f0':[1.0],'volume':[1.0]}))\n"
            "elif 'frame_synthesis' in url:\n"
            "    body=args[args.index('-d')+1] if '-d' in args else sys.stdin.read()\n"
            "    pathlib.Path(control,'frame.json').write_text(body,encoding='utf-8')\n"
            "    pathlib.Path(control,'frame.url').write_text(url,encoding='utf-8')\n"
            "    out=args[args.index('--output')+1] if '--output' in args else ''\n"
            "    if out: pathlib.Path(out).write_bytes(b'wav')\n"
            "    print(os.environ.get('MOCK_FRAME_HTTP','200'),end='')\n"
            "else:\n"
            "    print('unexpected curl url',file=sys.stderr)\n"
            "    raise SystemExit(7)\n",
            encoding="utf-8",
        )
        self.curl.chmod(0o755)

    def env(self, **extra):
        env = os.environ.copy()
        env["PATH"] = str(self.stub_dir) + os.pathsep + env.get("PATH", "/usr/bin:/bin")
        env["SOREN_ROOT"] = str(self.runtime)
        env["MOCK_CURL_LOG"] = str(self.log)
        env["MOCK_CURL_CONTROL_DIR"] = str(self.root)
        for name in list(env):
            if name.startswith("VOICEVOX"):
                del env[name]
        env.update(extra)
        return env

    def run_script(self, *args, input_text=None, **env_extra):
        return subprocess.run(
            ["bash", str(SCRIPT), *args],
            input=input_text,
            capture_output=True,
            text=True,
            env=self.env(**env_extra),
            timeout=10,
        )

    def score_file(self, text='{"notes":[{"key":60,"frame_length":15,"lyric":"あ"}]}'):
        path = self.root / "score.json"
        path.write_text(text, encoding="utf-8")
        return path

    def logged_urls(self):
        if not self.log.exists():
            return []
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [next((a for a in row if a.startswith("http")), "") for row in rows]

    def test_help_does_not_call_curl(self):
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--singers", result.stdout)
        self.assertFalse(self.log.exists())

    def test_synthesize_file_writes_wav_and_posts_expected_json(self):
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.read_bytes(), b"wav")
        query = json.loads((self.root / "query.json").read_text(encoding="utf-8"))
        frame = json.loads((self.root / "frame.json").read_text(encoding="utf-8"))
        self.assertEqual(query["notes"][0]["lyric"], "あ")
        self.assertIn("f0", frame)
        self.assertIn("speaker=6000", (self.root / "query.url").read_text(encoding="utf-8"))
        self.assertIn("speaker=3016", (self.root / "frame.url").read_text(encoding="utf-8"))

    def test_large_json_is_sent_on_stdin_not_curl_argument(self):
        large_lyric = "あ" * 50000
        score = self.score_file(json.dumps({"notes": [{"key": 60, "frame_length": 15, "lyric": large_lyric}]}, ensure_ascii=False))
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score))

        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        post_rows = [row for row in rows if "--data-binary" in row]
        self.assertEqual(len(post_rows), 2)
        for row in post_rows:
            self.assertIn("@-", row)
            self.assertNotIn("-d", row)
        query = json.loads((self.root / "query.json").read_text(encoding="utf-8"))
        self.assertEqual(query["notes"][0]["lyric"], large_lyric)

    def test_explicit_voicevox_sing_values_win_over_runtime_env_file(self):
        (self.runtime / ".env").write_text(
            "VOICEVOX_SING_SPEAKER=5999\n"
            "VOICEVOX_SING_TIMEOUT=9\n"
            "VOICEVOX_SING_SPEAKER_MAIN=2999\n",
            encoding="utf-8",
        )
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script(
            "-o", str(output), str(score),
            VOICEVOX_SING_SPEAKER="6123",
            VOICEVOX_SING_TIMEOUT="37",
            VOICEVOX_SING_SPEAKER_MAIN="3123",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("speaker=6123", (self.root / "query.url").read_text(encoding="utf-8"))
        self.assertIn("speaker=3123", (self.root / "frame.url").read_text(encoding="utf-8"))
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        post_rows = [row for row in rows if "--data-binary" in row]
        self.assertTrue(post_rows)
        for row in post_rows:
            self.assertEqual(row[row.index("--max-time") + 1], "37")

    def test_runtime_env_file_supplies_voicevox_url(self):
        (self.runtime / ".env").write_text("VOICEVOX_URL=http://runtime-voicevox.invalid:50021\n", encoding="utf-8")
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score))

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("runtime-voicevox.invalid" in url for url in self.logged_urls()))

    def test_explicit_voicevox_url_wins_over_runtime_env_file(self):
        (self.runtime / ".env").write_text("VOICEVOX_URL=http://runtime-voicevox.invalid:50021\n", encoding="utf-8")
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score), VOICEVOX_URL="http://explicit-voicevox.invalid:50021")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("explicit-voicevox.invalid" in url for url in self.logged_urls()))
        self.assertFalse(any("runtime-voicevox.invalid" in url for url in self.logged_urls()))

    def test_soren91_host_mode_selects_soren91_frame_speaker(self):
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score), VOICEVOX_SING_HOST_MODE="soren91")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("speaker=3014", (self.root / "frame.url").read_text(encoding="utf-8"))

    def test_invalid_score_is_rejected_before_frame_query(self):
        score = self.score_file("{not-json")
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score))

        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid score JSON", result.stderr)
        self.assertFalse((self.root / "query.json").exists())
        self.assertFalse(output.exists())

    def test_synthesis_http_failure_removes_output(self):
        score = self.score_file()
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), str(score), MOCK_FRAME_HTTP="500")

        self.assertEqual(result.returncode, 1)
        self.assertIn("HTTP 500", result.stderr)
        self.assertFalse(output.exists())

    def test_stdin_score_is_accepted(self):
        output = self.root / "out.wav"

        result = self.run_script("-o", str(output), "-", input_text='{"notes":[]}')

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.read_bytes(), b"wav")

    def test_unknown_option_is_rejected(self):
        result = self.run_script("--bogus")
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown option", result.stderr)

    def test_singers_lists_frame_decode_section(self):
        result = self.run_script("--singers")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sing_frame_audio_query", result.stdout)
        self.assertIn("frame_decode", result.stdout)

    def test_default_score_is_a_valid_nonempty_score(self):
        path = ROOT / "scripts" / "audio" / "data" / "songs" / "default.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsInstance(data.get("notes"), list)
        self.assertGreater(len(data["notes"]), 0)


if __name__ == "__main__":
    unittest.main()
