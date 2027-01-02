"""Contract and regression tests for ADR 0006 PR 15 (comment scripts migration)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import time
import unicodedata


REPO_ROOT = Path(__file__).resolve().parent.parent
COMMENT_DIR = REPO_ROOT / "scripts" / "comment"
POLL_WAIT = REPO_ROOT / "lib" / "poll_wait.sh"

COMMENT_FILE_NAMES = [
    "chat_worker.sh",
    "comment.sh",
    "comment_lib.sh",
    "comment_quality.sh",
    "comment_runtime_policy.sh",
    "comment_screen_context.sh",
    "comment_semantic_quality.py",
]
COMMENT_SHELL_NAMES = [name for name in COMMENT_FILE_NAMES if name.endswith(".sh")]
COMMENT_PYTHON_NAMES = [name for name in COMMENT_FILE_NAMES if name.endswith(".py")]


def write_executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def clean_env(**extra: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    env.update(extra)
    return env


def run_command(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 15,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(input=input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise AssertionError(f"command did not finish within {timeout} seconds: {argv}")
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)


def run_bash(
    script: str,
    *args: object,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 15,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return run_command(
        ["bash", "-c", script, "_", *[str(arg) for arg in args]],
        cwd=cwd,
        env=env,
        timeout=timeout,
        input_text=input_text,
    )


def run_worker(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    return run_command(argv, cwd=cwd, env=env, timeout=timeout)


def write_wrong_python(path: Path, tag: str = "WRONG") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "import os\n"
        "with open(os.environ.get('PR15_PY_LOG', '/dev/null'), 'a', encoding='utf-8') as fh:\n"
        f"    fh.write({tag!r} + '\\n')\n",
        encoding="utf-8",
    )


def make_fake_docich(tmp_path: Path) -> Path:
    """Copy the migrated canonical comment tree and install recording stubs beside it."""
    docich = tmp_path / "docich"
    comment_dir = docich / "scripts" / "comment"
    comment_dir.mkdir(parents=True, exist_ok=True)
    for name in COMMENT_FILE_NAMES:
        shutil.copy2(COMMENT_DIR / name, comment_dir / name)

    lib_dir = docich / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(POLL_WAIT, lib_dir / "poll_wait.sh")

    leaf = docich / "src" / "docich" / "comment" / "auxiliary_blocks.py"
    leaf.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "src" / "docich" / "comment" / "auxiliary_blocks.py", leaf)

    (lib_dir / "outbound_queue.sh").write_text(
        """# fixture outbound queue
printf 'DOCICH_OUTBOUND\n' >> "${PR15_OUTBOUND_LOG:-/dev/null}" 2>/dev/null || true
_comment_audio_lock_acquire() { return 0; }
_comment_audio_capacity_admit() { return 0; }
outbound_queue_consume_once() { return 1; }
outbound_queue_cleanup_sent() { return 0; }
""",
        encoding="utf-8",
    )

    scripts_lib = docich / "scripts" / "lib"
    scripts_lib.mkdir(parents=True, exist_ok=True)
    (scripts_lib / "outbound_queue.sh").write_text(
        'printf \'WRONG_OUTBOUND\\n\' >> "${PR15_OUTBOUND_LOG:-/dev/null}" 2>/dev/null || true\n',
        encoding="utf-8",
    )

    write_executable(
        docich / "scripts" / "audio" / "say_enqueue.sh",
        """#!/usr/bin/env bash
{
  printf 'DOCICH_SAY\n'
  printf 'ARGS'
  for arg in "$@"; do printf '|%s' "$arg"; done
  printf '\n'
  printf 'SAY_CONTEXT_LABEL=%s\n' "${SAY_CONTEXT_LABEL-}"
  printf 'SAY_VOICEVOX_SPEAKER_OVERRIDE=%s\n' "${SAY_VOICEVOX_SPEAKER_OVERRIDE-}"
  printf 'PWD=%s\n' "$PWD"
} >> "${PR15_SAY_LOG:?PR15_SAY_LOG is required}"
exit 0
""",
    )
    write_executable(
        docich / "scripts" / "audio" / "bilingual_comment_tts.sh",
        """#!/usr/bin/env bash
out=""
bundle=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    --bundle-dir) bundle="$2"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$out" ] && [ -n "$bundle" ] || exit 2
mkdir -p "$bundle"
printf 'wav\n' > "$out"
printf '%s\n' "$out" > "$bundle/playlist.txt"
printf 'caption\n' > "$bundle/captions.txt"
printf '{"segments":[]}\n' > "$bundle/translations.json"
{
  printf 'DOCICH_TTS\n'
  printf 'HELPER=%s\n' "${BILINGUAL_TTS_HELPER-}"
  printf 'SAY_CONTEXT_LABEL=%s\n' "${SAY_CONTEXT_LABEL-}"
  printf 'PWD=%s\n' "$PWD"
} >> "${PR15_TTS_LOG:?PR15_TTS_LOG is required}"
exit 0
""",
    )

    bilingual = docich / "src" / "docich" / "comment" / "bilingual.py"
    bilingual.parent.mkdir(parents=True, exist_ok=True)
    bilingual.write_text(
        """import json
import os
import sys

with open(os.environ.get('PR15_PY_LOG', '/dev/null'), 'a', encoding='utf-8') as fh:
    fh.write('DOCICH_BILINGUAL\\t' + os.path.abspath(__file__) + '\\t' + '\\t'.join(sys.argv[1:]) + '\\n')

def load(path):
    with open(path, encoding='utf-8') as stream:
        data = json.load(stream)
    segments = data.get('speech_segments')
    if not data.get('bilingual') or not isinstance(segments, list) or not segments:
        raise ValueError('not bilingual')
    return segments

try:
    if len(sys.argv) < 2:
        raise SystemExit(2)
    if sys.argv[1] == 'has-speech':
        load(sys.argv[2])
        raise SystemExit(0)
    if sys.argv[1] == 'extract-language':
        selected = [str(item.get('text') or '') for item in load(sys.argv[2]) if item.get('language') == sys.argv[3]]
        selected = [text for text in selected if text]
        if not selected:
            raise SystemExit(1)
        sys.stdout.write('\\n\\n'.join(selected))
        raise SystemExit(0)
    raise SystemExit(2)
except (OSError, ValueError, json.JSONDecodeError, IndexError):
    raise SystemExit(1)
""",
        encoding="utf-8",
    )

    viewer_memory = docich / "src" / "docich" / "comment" / "viewer_memory.py"
    viewer_memory.write_text(
        """import os
import sys

with open(os.environ.get('PR15_PY_LOG', '/dev/null'), 'a', encoding='utf-8') as fh:
    fh.write('DOCICH_VIEWER\\t' + os.path.abspath(__file__) + '\\t' + '\\t'.join(sys.argv[1:]) + '\\n')
if len(sys.argv) > 1 and sys.argv[1] == 'context':
    print('VIEWER_CONTEXT')
else:
    print('0')
""",
        encoding="utf-8",
    )

    fence = docich / "src" / "docich" / "runtime_audio_fence.py"
    fence.parent.mkdir(parents=True, exist_ok=True)
    fence.write_text(
        """import os
import sys

with open(os.environ.get('PR15_PY_LOG', '/dev/null'), 'a', encoding='utf-8') as fh:
    fh.write('DOCICH_FENCE\\t' + os.path.abspath(__file__) + '\\t' + '\\t'.join(sys.argv[1:]) + '\\n')
raise SystemExit(0)
""",
        encoding="utf-8",
    )

    write_executable(
        docich / "bin" / "docich-comment-profile",
        """#!/usr/bin/env bash
printf 'DOCICH_PROFILE\t' >> "${PR15_BIN_LOG:?PR15_BIN_LOG is required}"
printf '%s\n' "$0" >> "$PR15_BIN_LOG"
printf 'ARGS' >> "$PR15_BIN_LOG"
for arg in "$@"; do printf '|%s' "$arg" >> "$PR15_BIN_LOG"; done
printf '\n' >> "$PR15_BIN_LOG"
printf '{"schema":1,"game":"%s","game_state":"fixture state"}\n' "$1"
""",
    )
    write_executable(
        docich / "bin" / "docich-comment-classify",
        """#!/usr/bin/env bash
printf 'DOCICH_CLASSIFY\t%s\t' "$0" >> "${PR15_BIN_LOG:?PR15_BIN_LOG is required}"
printf 'ARGS' >> "$PR15_BIN_LOG"
for arg in "$@"; do printf '|%s' "$arg" >> "$PR15_BIN_LOG"; done
printf '\n' >> "$PR15_BIN_LOG"
printf '[{"index":0,"user":"viewer","comment":"hello","category":"question","is_english":false}]\n'
""",
    )
    write_executable(
        docich / "bin" / "docich-comment-screen",
        """#!/usr/bin/env bash
{
  printf 'DOCICH_SCREEN\n'
  printf 'ARGS'
  for arg in "$@"; do printf '|%s' "$arg"; done
  printf '\nPWD=%s\n' "$PWD"
} >> "${PR15_BIN_LOG:?PR15_BIN_LOG is required}"
printf 'screen reply\n'
""",
    )
    return docich


def make_fake_soren(tmp_path: Path) -> Path:
    soren = tmp_path / "soren"
    (soren / "logs").mkdir(parents=True, exist_ok=True)
    (soren / "lib").mkdir(parents=True, exist_ok=True)
    (soren / "workers").mkdir(parents=True, exist_ok=True)

    write_executable(
        soren / "say_enqueue.sh",
        """#!/usr/bin/env bash
printf 'WRONG_SAY\n' >> "${PR15_SAY_LOG:-/dev/null}" 2>/dev/null || true
exit 0
""",
    )
    (soren / "lib" / "poll_wait.sh").write_text(
        'printf \'WRONG_POLL\\n\' >> "${PR15_POLL_LOG:-/dev/null}" 2>/dev/null || true\n'
        'docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }\n'
        'docich_poll_interval() { printf \'1\'; }\n',
        encoding="utf-8",
    )
    (soren / "lib" / "outbound_queue.sh").write_text(
        'printf \'WRONG_OUTBOUND\\n\' >> "${PR15_OUTBOUND_LOG:-/dev/null}" 2>/dev/null || true\n',
        encoding="utf-8",
    )
    for name in (
        "comment_bilingual.py",
        "comment_viewer_memory.py",
        "comment_semantic_quality.py",
        "runtime_audio_fence.py",
    ):
        write_wrong_python(soren / "lib" / name)
    return soren


def write_chat_clip_queue(soren: Path) -> None:
    (soren / "lib" / "chat_clip_queue.sh").write_text(
        'printf \'soren\\n\' >> "${PR15_CLIP_LOG:?PR15_CLIP_LOG is required}"\n'
        '_process_clip_queue() { return 0; }\n',
        encoding="utf-8",
    )


def write_worker_wrapper(soren: Path, docich: Path) -> Path:
    wrapper = soren / "workers" / "chat_worker.sh"
    write_executable(
        wrapper,
        f"""#!/bin/bash
export SOREN_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export DOCICH_ROOT={shlex.quote(str(docich))}
. "$DOCICH_ROOT/scripts/comment/chat_worker.sh"
exit $?
""",
    )
    return wrapper


def write_cmdline_recording_eloop(soren: Path, marker: Path) -> None:
    (soren / "eloop_lib.sh").write_text(
        f"""cmdline=""
if [ -r "/proc/$$/cmdline" ]; then
	cmdline=$(tr '\\0' ' ' < "/proc/$$/cmdline")
else
	cmdline=$(ps -ww -o command= -p "$$" 2>/dev/null || true)
fi
{{
	printf 'cmdline=%s\\n' "$cmdline"
	printf 'cwd=%s\\n' "$PWD"
	printf 'soren=%s\\n' "$SOREN_ROOT"
}} > {shlex.quote(str(marker))}
return 1
""",
        encoding="utf-8",
    )


def write_minimal_eloop(soren: Path, marker: Path | None = None) -> None:
    record = ""
    if marker is not None:
        record = (
            "{\n"
            "\tprintf 'env=%s\\n' \"${PR15_ENV_VALUE-}\"\n"
            "\tprintf 'reexec=%s\\n' \"${CHAT_WORKER_ENV_REEXEC-}\"\n"
            "\tprintf 'soren=%s\\n' \"$SOREN_ROOT\"\n"
            "\tprintf 'cwd=%s\\n' \"$PWD\"\n"
            f"}} > {shlex.quote(str(marker))}\n"
        )
    (soren / "eloop_lib.sh").write_text(
        record
        + """_kill_comment_gen() { return 0; }
outbound_queue_consume_once() { return 1; }
outbound_queue_cleanup_sent() { return 0; }
""",
        encoding="utf-8",
    )


def wait_until_pid_file_removed(path: Path, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not path.exists(), f"pid file remained: {path}"


def test_migrated_comment_files_syntax_and_modes(tmp_path: Path) -> None:
    assert sorted(path.name for path in COMMENT_DIR.iterdir() if path.is_file()) == sorted(COMMENT_FILE_NAMES)
    for name in COMMENT_SHELL_NAMES:
        script = COMMENT_DIR / name
        assert script.is_file(), f"missing migrated script: {script}"
        res = run_command(["bash", "-n", str(script)], timeout=10)
        assert res.returncode == 0, res.stderr

    cache_dir = tmp_path / "pycache"
    env = clean_env(PYTHONPYCACHEPREFIX=str(cache_dir))
    res = run_command(
        ["python3", "-m", "py_compile", str(COMMENT_DIR / "comment_semantic_quality.py")],
        env=env,
        timeout=10,
    )
    assert res.returncode == 0, res.stderr

    for name in COMMENT_FILE_NAMES:
        mode = stat.S_IMODE((COMMENT_DIR / name).stat().st_mode)
        expected = 0o755 if name == "chat_worker.sh" else 0o644
        assert mode == expected, f"{name}: mode {mode:o} != {expected:o}"


def _write_comment_active_game(tmp_path: Path, game: str = "twenty48") -> Path:
    canonical = tmp_path / "state" / "game_switch.json"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text(json.dumps({"active": {"game": game}}), encoding="utf-8")
    return canonical


def _run_legacy_profile_sanitizer(tmp_path: Path, blurb_expression: str, *, game: str = "twenty48") -> dict:
    canonical = _write_comment_active_game(tmp_path, game)
    launcher = tmp_path / "profile-launcher"
    write_executable(
        launcher,
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"print(json.dumps({{'schema': 1, 'game': sys.argv[1], 'blurb': {blurb_expression}}}, ensure_ascii=False))\n",
    )
    result = run_bash(
        "source \"$1\"; export DOCICH_GAME_SWITCH_CANONICAL_FILE=\"$2\" DOCICH_COMMENT_PROFILE=\"$3\"; "
        "_comment_game_profile",
        COMMENT_DIR / "comment.sh",
        canonical,
        launcher,
        cwd=tmp_path,
        env=clean_env(),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_legacy_profile_sanitizer_keeps_a_bounded_one_line_blurb(tmp_path: Path) -> None:
    assert _run_legacy_profile_sanitizer(tmp_path, "'profile説明'") == {
        "game": "twenty48", "blurb": "profile説明"}


def test_legacy_profile_sanitizer_accepts_a_canonical_underscore_game_name(tmp_path: Path) -> None:
    assert _run_legacy_profile_sanitizer(
        tmp_path, "'profile説明'", game="information_engineering-view") == {
            "game": "information_engineering-view", "blurb": "profile説明"}


def test_legacy_profile_sanitizer_rejects_a_multiline_blurb(tmp_path: Path) -> None:
    assert _run_legacy_profile_sanitizer(tmp_path, "'一行目\\n二行目'") == {"game": "twenty48"}


def test_legacy_profile_sanitizer_rejects_an_overlong_blurb(tmp_path: Path) -> None:
    assert _run_legacy_profile_sanitizer(tmp_path, "'あ' * 301") == {"game": "twenty48"}


def test_legacy_ops_context_prefers_the_profile_blurb(tmp_path: Path) -> None:
    canonical = _write_comment_active_game(tmp_path)
    profile = tmp_path / "profile.json"

    def first_ops_line(game: str, blurb: str) -> str:
        canonical.write_text(json.dumps({"active": {"game": game}}), encoding="utf-8")
        profile.write_text(json.dumps({
            "schema": 1,
            "game": game,
            "blurb": blurb,
        }, ensure_ascii=False), encoding="utf-8")
        result = run_bash(
            "source \"$1\"; export DOCICH_GAME_SWITCH_CANONICAL_FILE=\"$2\" ELOOP_LIB_DIR=\"$4\"; "
            "profile=$(cat \"$3\"); _build_comment_ops_context main \"$profile\" | sed -n '1p'",
            COMMENT_DIR / "comment.sh",
            canonical,
            profile,
            tmp_path,
            cwd=tmp_path,
            env=clean_env(),
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    assert first_ops_line("twenty48", "config intro の説明") == (
        "- いまのメイン画面: twenty48 — config intro の説明")
    # The legacy static table had no speedrun entry at all; the profile field
    # therefore fixes a bare screen-name line rather than merely rewording it.
    assert first_ops_line("hanjuku-speedrun", "speedrun profile の説明") == (
        "- いまのメイン画面: hanjuku-speedrun — speedrun profile の説明")


def test_comment_scripts_have_no_legacy_paths() -> None:
    forbidden = [
        "./say_enqueue.sh",
        "$ELOOP_LIB_DIR/say_enqueue.sh",
        "$ELOOP_LIB_DIR/lib/comment_bilingual.py",
        "$ELOOP_LIB_DIR/lib/comment_viewer_memory.py",
        "$ELOOP_LIB_DIR/lib/comment_semantic_quality.py",
        "$ELOOP_LIB_DIR/lib/raid_research.py",
        "$ELOOP_LIB_DIR/lib/runtime_audio_fence.py",
        "$_COMMENT_MODULE_DIR/../lib/outbound_queue.sh",
        "$helper_root/lib/comment_bilingual.py",
        "$helper_root/say_enqueue.sh",
        "$helper_root/bilingual_comment_tts.sh",
        "/home/ubuntu/docich/bin/docich-comment-",
    ]
    for path in COMMENT_DIR.glob("*.sh"):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"{path.name}: legacy path remains: {needle}"


def test_comment_docich_root_literals_exist_in_repo() -> None:
    literals: set[str] = set()
    for path in COMMENT_DIR.glob("*.sh"):
        literals.update(re.findall(r"\$(?:\{_COMMENT_DOCICH_ROOT:-\.\}|_COMMENT_DOCICH_ROOT)/([A-Za-z0-9_./-]+)", path.read_text(encoding="utf-8")))
    assert literals
    for relative in literals:
        target = REPO_ROOT / relative
        assert target.is_file() or target.is_dir(), f"missing docich target: {relative}"
    expected = {
        "lib/outbound_queue.sh",
        "lib/poll_wait.sh",
        "bin/docich-comment-profile",
        "bin/docich-comment-classify",
        "bin/docich-comment-screen",
        "src/docich/comment/bilingual.py",
        "src/docich/comment/viewer_memory.py",
        "src/docich/comment/raid_research.py",
        "scripts/comment/comment_semantic_quality.py",
        "src/docich/runtime_audio_fence.py",
        "src/docich/weather_audio_consumer.py",
        "scripts/audio/say_enqueue.sh",
        "scripts/audio/bilingual_comment_tts.sh",
    }
    assert expected.issubset(literals)


def test_comment_scripts_derive_docich_root_from_own_location_without_export(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    stale = tmp_path / "stale"
    for name in ("comment.sh", "comment_lib.sh", "comment_screen_context.sh"):
        script = docich / "scripts" / "comment" / name
        res = run_bash(
            'source "$1"; printf "%s\n" "$_COMMENT_DOCICH_ROOT"; env',
            script,
            env=clean_env(DOCICH_ROOT=str(stale), PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
        )
        assert res.returncode == 0, res.stderr
        lines = res.stdout.splitlines()
        assert lines, "missing _COMMENT_DOCICH_ROOT output"
        assert os.path.realpath(lines[0]) == os.path.realpath(docich)
        assert not any(line.startswith("_COMMENT_DOCICH_ROOT=") for line in lines[1:])


def test_comment_helpers_and_state_split_between_docich_and_soren(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    (soren / "tmp" / "state").mkdir(parents=True, exist_ok=True)
    queue = soren / "tmp" / ".comment_queue"
    queue.mkdir(parents=True, exist_ok=True)
    batch = soren / "batch.txt"
    batch.write_text("視聴者: 何位ですか？\n", encoding="utf-8")
    ctx = soren / "game_switch.json"
    ctx.write_text(json.dumps({"active": {"game": "hanjuku-hero"}}), encoding="utf-8")

    target = "tmp/.comment_queue/item.txt"
    (soren / target).write_text("返信\n", encoding="utf-8")
    (queue / "item.meta.json").write_text(
        json.dumps(
            {
                "bilingual": True,
                "speech_segments": [
                    {"language": "en", "role": "reply", "text": "We are third."},
                    {"language": "ja", "role": "translation", "text": "今3位です。"},
                ],
            }
        ),
        encoding="utf-8",
    )
    fence_target = "tmp/.comment_queue/x_hanjuku_commentary.txt"
    (soren / fence_target).write_text("実況\n", encoding="utf-8")

    py_log = tmp_path / "py.log"
    say_log = tmp_path / "say.log"
    tts_log = tmp_path / "tts.log"
    bin_log = tmp_path / "bin.log"
    outbound_log = tmp_path / "outbound.log"
    script = """
log() { :; }
ai_generate_list() { printf 'base\n'; }
source "$1"
source "$2"
source "$3"

printf 'viewer:\n'
_build_comment_viewer_memory_context "$PR15_BATCH" twitch standard
printf 'viewer_rc=%s\n' "$?"

if _classify_comments "$PR15_BATCH" >/dev/null; then printf 'classify_rc=0\n'; else printf 'classify_rc=%s\n' "$?"; fi
profile=$(_comment_game_profile)
printf 'profile_rc=%s\n' "$?"
printf 'profile=%s\n' "$profile"

if _comment_has_bilingual_speech "$PR15_TARGET"; then printf 'bilingual_has_rc=0\n'; else printf 'bilingual_has_rc=%s\n' "$?"; fi
RADIO_SAY_RATE=1
if _comment_play_japanese_translation_fallback "$PR15_TARGET" "" comment; then printf 'ja_fallback_rc=0\n'; else printf 'ja_fallback_rc=%s\n' "$?"; fi
if _comment_play_bilingual_speech "$PR15_TARGET" "" comment; then printf 'bilingual_play_rc=0\n'; else printf 'bilingual_play_rc=%s\n' "$?"; fi
if _comment_runtime_fence_valid "$PR15_FENCE_TARGET"; then printf 'fence_rc=0\n'; else printf 'fence_rc=%s\n' "$?"; fi
classification_json='[]'
attempt=1
if COMMENT_SCREEN_CONTEXT_ENABLED=1 DOCICH_ALLOW_REAL_AI=1 _docich_screen_route COMMENT "$PR15_BATCH" 1 5 _comment_is_valid_generation_candidate "$PR15_LAST_AGENT" "$PR15_FAILURE_KIND" >/dev/null; then printf 'screen_rc=0\n'; else printf 'screen_rc=%s\n' "$?"; fi
"""
    res = run_bash(
        script,
        docich / "scripts" / "comment" / "comment.sh",
        docich / "scripts" / "comment" / "comment_lib.sh",
        docich / "scripts" / "comment" / "comment_screen_context.sh",
        cwd=soren,
        env=clean_env(
            PR15_BATCH=str(batch),
            PR15_TARGET=target,
            PR15_FENCE_TARGET=fence_target,
            PR15_LAST_AGENT=str(tmp_path / "last-agent"),
            PR15_FAILURE_KIND=str(tmp_path / "failure-kind"),
            PR15_PY_LOG=str(py_log),
            PR15_SAY_LOG=str(say_log),
            PR15_TTS_LOG=str(tts_log),
            PR15_BIN_LOG=str(bin_log),
            PR15_OUTBOUND_LOG=str(outbound_log),
            DOCICH_GAME_SWITCH_CANONICAL_FILE=str(ctx),
        ),
        timeout=20,
    )
    assert res.returncode == 0, res.stderr
    for marker in (
        "viewer_rc=0",
        "classify_rc=0",
        "profile_rc=0",
        "bilingual_has_rc=0",
        "ja_fallback_rc=0",
        "bilingual_play_rc=0",
        "fence_rc=0",
        "screen_rc=0",
    ):
        assert marker in res.stdout, res.stdout
    assert "VIEWER_CONTEXT" in res.stdout
    assert '"game":"hanjuku-hero"' in res.stdout

    outbound_text = outbound_log.read_text(encoding="utf-8")
    assert "DOCICH_OUTBOUND" in outbound_text
    assert "WRONG_OUTBOUND" not in outbound_text

    py_text = py_log.read_text(encoding="utf-8")
    assert str(docich / "src" / "docich" / "comment" / "viewer_memory.py") in py_text
    assert str(docich / "src" / "docich" / "comment" / "bilingual.py") in py_text
    assert str(docich / "src" / "docich" / "runtime_audio_fence.py") in py_text
    assert str(soren / "lib") not in py_text
    assert "WRONG" not in py_text
    assert "--state\ttmp/state/comment_viewer_memory.json" in py_text

    say_text = say_log.read_text(encoding="utf-8")
    assert "DOCICH_SAY" in say_text
    assert "WRONG_SAY" not in say_text
    assert "--wav-playlist" in say_text
    assert "comment:ja-fallback" in say_text
    assert f"PWD={soren}" in say_text

    tts_text = tts_log.read_text(encoding="utf-8")
    assert f"HELPER={docich / 'src' / 'docich' / 'comment' / 'bilingual.py'}" in tts_text

    bin_text = bin_log.read_text(encoding="utf-8")
    assert str(docich / "bin" / "docich-comment-classify") in bin_text
    assert str(docich / "bin" / "docich-comment-profile") in bin_text
    assert "DOCICH_SCREEN" in bin_text


def test_comment_helper_environment_overrides_win_over_docich_defaults(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    batch = tmp_path / "comments.txt"
    batch.write_text("viewer: hello\n", encoding="utf-8")
    custom_log = tmp_path / "custom.log"

    classifier = tmp_path / "custom-classify"
    write_executable(
        classifier,
        """#!/usr/bin/env bash
printf 'CUSTOM_CLASSIFY\n' >> "${PR15_CUSTOM_LOG:?}"
printf '[]\n'
""",
    )
    res = run_bash(
        'log() { :; }; source "$1"; _classify_comments "$2" >/dev/null',
        docich / "scripts" / "comment" / "comment.sh",
        batch,
        cwd=soren,
        env=clean_env(
            DOCICH_COMMENT_CLASSIFIER=str(classifier),
            PR15_CUSTOM_LOG=str(custom_log),
            PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log"),
        ),
    )
    assert res.returncode == 0, res.stderr
    assert "CUSTOM_CLASSIFY" in custom_log.read_text(encoding="utf-8")

    custom_log.write_text("", encoding="utf-8")
    profile = tmp_path / "custom-profile"
    write_executable(
        profile,
        """#!/usr/bin/env bash
printf 'CUSTOM_PROFILE\n' >> "${PR15_CUSTOM_LOG:?}"
printf '{"schema":1,"game":"%s","game_state":"custom"}\n' "$1"
""",
    )
    ctx = tmp_path / "game_switch.json"
    ctx.write_text(json.dumps({"active": {"game": "hanjuku-hero"}}), encoding="utf-8")
    res = run_bash(
        'source "$1"; _comment_game_profile',
        docich / "scripts" / "comment" / "comment.sh",
        cwd=soren,
        env=clean_env(
            DOCICH_COMMENT_PROFILE=str(profile),
            DOCICH_GAME_SWITCH_CANONICAL_FILE=str(ctx),
            PR15_CUSTOM_LOG=str(custom_log),
            PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log"),
        ),
    )
    assert res.returncode == 0, res.stderr
    assert '"game":"hanjuku-hero"' in res.stdout
    assert "CUSTOM_PROFILE" in custom_log.read_text(encoding="utf-8")

    custom_log.write_text("", encoding="utf-8")
    screen = tmp_path / "custom-screen"
    write_executable(
        screen,
        """#!/usr/bin/env bash
printf 'CUSTOM_SCREEN\n' >> "${PR15_CUSTOM_LOG:?}"
printf 'custom screen reply\n'
""",
    )
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt\n", encoding="utf-8")
    script = """
ai_generate_list() { printf 'base\n'; }
source "$1"
classification_json='[]'
attempt=1
COMMENT_SCREEN_CONTEXT_ENABLED=1 DOCICH_ALLOW_REAL_AI=1 _docich_screen_route COMMENT "$2" 1 5 _comment_is_valid_generation_candidate "$3" "$4" >/dev/null
"""
    res = run_bash(
        script,
        docich / "scripts" / "comment" / "comment_screen_context.sh",
        prompt,
        tmp_path / "last-agent",
        tmp_path / "failure-kind",
        cwd=soren,
        env=clean_env(DOCICH_COMMENT_SCREEN_CLI=str(screen), PR15_CUSTOM_LOG=str(custom_log)),
    )
    assert res.returncode == 0, res.stderr
    assert "CUSTOM_SCREEN" in custom_log.read_text(encoding="utf-8")


def test_chat_worker_exits_78_when_soren_root_is_missing(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    missing = tmp_path / "missing-soren"
    res = run_worker(
        ["bash", str(docich / "scripts" / "comment" / "chat_worker.sh")],
        cwd=caller,
        env=clean_env(SOREN_ROOT=str(missing), DOCICH_ROOT=str(tmp_path / "stale")),
    )
    assert res.returncode == 78
    assert "SOREN_ROOT" in res.stderr
    assert not missing.exists()
    assert not (caller / "tmp").exists()


def test_chat_worker_exits_78_when_eloop_lib_is_missing(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    res = run_worker(
        ["bash", str(docich / "scripts" / "comment" / "chat_worker.sh")],
        cwd=caller,
        env=clean_env(SOREN_ROOT=str(soren), DOCICH_ROOT=str(tmp_path / "stale")),
    )
    assert res.returncode == 78
    assert "eloop_lib.sh" in res.stderr
    assert not (soren / "tmp" / "state" / "chat_worker.pid").exists()
    assert not (caller / "tmp").exists()


def test_chat_worker_exits_78_when_eloop_lib_source_fails(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    marker = tmp_path / "eloop-marker"
    (soren / "eloop_lib.sh").write_text(
        'printf "sourced\\n" > "$PR15_ELOOP_MARKER"\nreturn 1\n',
        encoding="utf-8",
    )
    res = run_worker(
        ["bash", str(docich / "scripts" / "comment" / "chat_worker.sh")],
        cwd=caller,
        env=clean_env(
            SOREN_ROOT=str(soren),
            DOCICH_ROOT=str(tmp_path / "stale"),
            PR15_ELOOP_MARKER=str(marker),
        ),
    )
    assert res.returncode == 78
    assert "読込に失敗" in res.stderr
    assert marker.read_text(encoding="utf-8") == "sourced\n"
    assert not (soren / "tmp" / "state" / "chat_worker.pid").exists()


def test_chat_worker_normalises_relative_soren_root(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    marker = tmp_path / "relative-root-marker"
    (soren / "eloop_lib.sh").write_text(
        'printf "%s\\n" "$SOREN_ROOT" > "$PR15_ELOOP_MARKER"\nreturn 1\n',
        encoding="utf-8",
    )
    res = run_worker(
        ["bash", str(docich / "scripts" / "comment" / "chat_worker.sh")],
        cwd=tmp_path,
        env=clean_env(SOREN_ROOT="soren", PR15_ELOOP_MARKER=str(marker)),
    )
    assert res.returncode == 78
    assert "読込に失敗" in res.stderr
    assert "読めません" not in res.stderr
    seen = marker.read_text(encoding="utf-8").strip()
    assert os.path.isabs(seen), seen
    assert os.path.realpath(seen) == os.path.realpath(soren)
    assert not (soren / "tmp" / "state" / "chat_worker.pid").exists()


def test_chat_worker_reexec_keeps_wrapper_cmdline_when_sourced(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    marker = tmp_path / "cmdline-marker"
    write_cmdline_recording_eloop(soren, marker)
    wrapper = write_worker_wrapper(soren, docich)
    res = run_worker(
        ["bash", str(wrapper), "dociai"],
        cwd=soren,
        env=clean_env(DOCICH_ROOT=str(tmp_path / "stale")),
    )
    assert res.returncode == 78
    values = dict(
        line.split("=", 1)
        for line in marker.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    assert "workers/chat_worker.sh" in values["cmdline"]
    assert "scripts/comment" not in values["cmdline"]
    assert os.path.realpath(values["cwd"]) == os.path.realpath(soren)
    assert os.path.realpath(values["soren"]) == os.path.realpath(soren)
    assert not (soren / "tmp" / "state" / "chat_worker.pid").exists()


def test_chat_worker_direct_execution_reexecs_itself(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    marker = tmp_path / "cmdline-marker"
    write_cmdline_recording_eloop(soren, marker)
    write_worker_wrapper(soren, docich)
    worker = docich / "scripts" / "comment" / "chat_worker.sh"
    res = run_worker(
        ["bash", str(worker), "dociai"],
        cwd=tmp_path,
        env=clean_env(SOREN_ROOT=str(soren)),
    )
    assert res.returncode == 78
    cmdline = next(
        line.split("=", 1)[1]
        for line in marker.read_text(encoding="utf-8").splitlines()
        if line.startswith("cmdline=")
    )
    assert str(worker) in cmdline
    assert "workers/chat_worker.sh" not in cmdline


def test_chat_worker_runs_from_soren_root_and_reexec_reads_env(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    marker = tmp_path / "worker-marker"
    write_minimal_eloop(soren, marker)
    write_chat_clip_queue(soren)
    wrapper = write_worker_wrapper(soren, docich)
    (soren / ".env").write_text("PR15_ENV_VALUE=from-soren-env\n", encoding="utf-8")
    (soren / "tmp" / "state").mkdir(parents=True, exist_ok=True)
    (soren / "tmp" / "state" / "chat_worker.paused").write_text("", encoding="utf-8")
    (soren / "tmp" / "stop").write_text("", encoding="utf-8")
    env = clean_env(
        PR15_CLIP_LOG=str(tmp_path / "clip.log"),
        WORKER_PID_HEARTBEAT_INTERVAL="1",
    )
    res = run_worker(["bash", str(wrapper), "dociai"], cwd=tmp_path, env=env)
    assert res.returncode == 0, res.stderr
    values = dict(
        line.split("=", 1)
        for line in marker.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    assert values["env"] == "from-soren-env"
    assert values["reexec"] == ""
    assert os.path.isabs(values["soren"])
    assert os.path.realpath(values["soren"]) == os.path.realpath(soren)
    assert os.path.realpath(values["cwd"]) == os.path.realpath(soren)
    wait_until_pid_file_removed(soren / "tmp" / "state" / "chat_worker.pid")


def test_chat_worker_prefers_docich_poll_wait_and_soren_chat_clip_queue(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    poll_log = tmp_path / "poll.log"
    clip_log = tmp_path / "clip.log"
    (docich / "lib" / "poll_wait.sh").write_text(
        'printf \'docich\\n\' >> "${PR15_POLL_LOG:?}"\n'
        'docich_poll_sleep() { sleep "${1:-1}" 2>/dev/null || true; }\n'
        'docich_poll_interval() { printf \'1\'; }\n',
        encoding="utf-8",
    )
    write_minimal_eloop(soren)
    write_chat_clip_queue(soren)
    wrapper = write_worker_wrapper(soren, docich)
    (soren / "tmp" / "state").mkdir(parents=True, exist_ok=True)
    (soren / "tmp" / "state" / "chat_worker.paused").write_text("", encoding="utf-8")
    (soren / "tmp" / "stop").write_text("", encoding="utf-8")
    res = run_worker(
        ["bash", str(wrapper), "dociai"],
        cwd=tmp_path,
        env=clean_env(
            PR15_POLL_LOG=str(poll_log),
            PR15_CLIP_LOG=str(clip_log),
            WORKER_PID_HEARTBEAT_INTERVAL="1",
        ),
    )
    assert res.returncode == 0, res.stderr
    assert "docich" in poll_log.read_text(encoding="utf-8")
    assert "WRONG_POLL" not in poll_log.read_text(encoding="utf-8")
    assert clip_log.read_text(encoding="utf-8") == "soren\n"
    wait_until_pid_file_removed(soren / "tmp" / "state" / "chat_worker.pid")


def semantic_rc(docich: Path, soren: Path, response: str, prompt: Path, extra_env: dict[str, str] | None = None) -> int:
    env = clean_env(COMMENT_SEMANTIC_QUALITY_ENABLED="1", PR15_OUTBOUND_LOG=str(prompt.parent / "outbound.log"))
    env.update(extra_env or {})
    res = run_bash(
        'source "$1"; if _comment_semantic_quality_accepts "$2" "$3"; then printf \'rc=0\\n\'; else printf \'rc=%s\\n\' "$?"; fi',
        docich / "scripts" / "comment" / "comment.sh",
        response,
        prompt,
        cwd=soren,
        env=env,
    )
    assert res.returncode == 0, res.stderr
    return int(res.stdout.strip().split("=", 1)[1])


def test_comment_semantic_quality_rejects_candidate_via_docich_path(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("【返信対象コメント（今回）】\n視聴者: 何位ですか？\n", encoding="utf-8")

    assert semantic_rc(docich, soren, "頑張ってください。", prompt) == 1
    assert semantic_rc(docich, soren, "今3位です。", prompt) == 0

    # The opt-out skips the real helper, which would otherwise reject this reply.
    assert semantic_rc(docich, soren, "頑張ってください。", prompt, {"COMMENT_SEMANTIC_QUALITY_ENABLED": "0"}) == 0

    # rc=2 from the docich helper remains fail-open, as before.
    failopen_root = tmp_path / "failopen"
    failopen_docich = make_fake_docich(failopen_root)
    failopen_soren = make_fake_soren(failopen_root)
    failopen_log = tmp_path / "failopen.log"
    (failopen_docich / "scripts" / "comment" / "comment_semantic_quality.py").write_text(
        "import os\n"
        "with open(os.environ['PR15_FAILOPEN_LOG'], 'a', encoding='utf-8') as log:\n"
        "    log.write('FAILOPEN_CALLED\\n')\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    assert semantic_rc(
        failopen_docich, failopen_soren, "頑張ってください。", prompt, {"PR15_FAILOPEN_LOG": str(failopen_log)}
    ) == 0
    assert failopen_log.read_text(encoding="utf-8") == "FAILOPEN_CALLED\n"


def test_eloop_order_double_source_keeps_final_definitions_without_recursion(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    radio_engine = tmp_path / "radio_engine.sh"
    radio_engine.write_text("_is_valid_comment_talk() { return 0; }\n", encoding="utf-8")
    scheduler = tmp_path / "scheduler.sh"
    scheduler.write_text("# fixture scheduler\n", encoding="utf-8")
    script = """
ai_generate_list() { printf 'base-ai\n'; }
source "$1"
source "$2"
source "$3"
source "$4"
source "$5"
source "$6"
source "$7"
source "$1"
source "$2"
source "$3"
source "$4"
source "$5"
source "$6"
source "$7"

if declare -f _is_valid_comment_talk | grep -q '_comment_runtime_policy_base_is_valid_comment_talk'; then
	printf 'runtime_wrapper=yes\n'
else
	printf 'runtime_wrapper=no\n'
fi
if declare -f _comment_runtime_policy_base_is_valid_comment_talk | grep -qF '_comment_runtime_policy_base_is_valid_comment_talk "$talk"'; then
	printf 'base_recursive=yes\n'
else
	printf 'base_recursive=no\n'
fi
if _is_valid_comment_talk '太郎さん、こんにちは。'; then printf 'plain_rc=0\n'; else printf 'plain_rc=1\n'; fi
if _is_valid_comment_talk '今日は順調です。'; then printf 'normal_rc=0\n'; else printf 'normal_rc=1\n'; fi
ai_generate_list prompt arg2
if declare -F _docich_screen_base_ai_generate_list >/dev/null; then printf 'screen_base=yes\n'; else printf 'screen_base=no\n'; fi
"""
    args = [
        radio_engine,
        docich / "scripts" / "comment" / "comment_quality.sh",
        docich / "scripts" / "comment" / "comment.sh",
        docich / "scripts" / "comment" / "comment_runtime_policy.sh",
        docich / "scripts" / "comment" / "comment_lib.sh",
        scheduler,
        docich / "scripts" / "comment" / "comment_screen_context.sh",
    ]
    res = run_bash(
        script,
        *args,
        cwd=tmp_path,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log"), PATH="/usr/bin:/bin"),
        timeout=20,
    )
    assert res.returncode == 0, res.stderr
    assert "runtime_wrapper=yes" in res.stdout
    assert "base_recursive=no" in res.stdout
    assert "plain_rc=1" in res.stdout
    assert "normal_rc=0" in res.stdout
    assert res.stdout.count("base-ai") == 1
    assert "screen_base=yes" in res.stdout


def test_comment_candidate_validator_repairs_known_viewer_honorifics(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    radio_engine = tmp_path / "radio_engine.sh"
    radio_engine.write_text("_is_valid_comment_talk() { return 0; }\n", encoding="utf-8")
    batch = tmp_path / "batch.txt"
    batch.write_text("ボブ: こんにちは\n", encoding="utf-8")
    script = """
source "$1"
source "$2"
source "$3"
_contains_provider_error_text() { return 1; }
_comment_guard_japanese_text() { printf '%s' "$1"; }
_clean_comment_talk() { printf '%s' "$1"; }
_sanitize_onair_text() { cat; }
_comment_semantic_quality_accepts() { return 0; }
comment_batch_file="$4"
rc=0
_comment_generation_candidate_exit_code "ボブさん、こんにちは。今日はいい天気ですね。" || rc=$?
printf 'with_batch=%s\n' "$rc"
rc=0
_comment_generation_candidate_exit_code "同志ボブ、こんにちは。今日はいい天気ですね。

===COMMENT_ADVICE===
ボブ: 改善点を記録。
===COMMENT_ADVICE===" || rc=$?
printf 'with_auxiliary_blocks=%s\n' "$rc"
comment_batch_file=""
rc=0
_comment_generation_candidate_exit_code "ボブさん、こんにちは。今日はいい天気ですね。" || rc=$?
printf 'without_batch=%s\n' "$rc"
"""
    res = run_bash(
        script,
        radio_engine,
        docich / "scripts" / "comment" / "comment.sh",
        docich / "scripts" / "comment" / "comment_runtime_policy.sh",
        batch,
        cwd=tmp_path,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log"), PATH="/usr/bin:/bin"),
        timeout=20,
    )
    assert res.returncode == 0, res.stderr
    assert "with_batch=0" in res.stdout
    assert "with_auxiliary_blocks=0" in res.stdout
    assert "without_batch=14" in res.stdout


def test_runtime_policy_capture_does_not_capture_own_wrapper(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    script = """
generate_comment_response() { printf 'base\n'; }
source "$1"
source "$1"
# comment_runtime_policy.sh defines its own debounce/card gates; stub them only
# after sourcing so the wrapper reaches the captured base exactly once.
_comment_debounce_wait() { return 0; }
_comment_card_consolidation_gate() { return 0; }
generate_comment_response
if declare -f _comment_runtime_policy_base_generate_comment_response | grep -qF '_comment_runtime_policy_base_generate_comment_response "$@"'; then
	printf 'base_recursive=yes\n'
else
	printf 'base_recursive=no\n'
fi
"""
    res = run_bash(
        script,
        docich / "scripts" / "comment" / "comment_runtime_policy.sh",
        cwd=tmp_path,
        env=clean_env(),
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.count("base\n") == 1
    assert "base_recursive=no" in res.stdout


def test_comment_quality_pure_contracts(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    quality = docich / "scripts" / "comment" / "comment_quality.sh"

    def fallback_rc(text: str) -> int:
        res = run_bash(
            'source "$1"; _comment_quality_fallback',
            quality,
            env=clean_env(),
            input_text=text,
        )
        return res.returncode

    assert fallback_rc("今日は順調です。") == 0
    assert fallback_rc("") == 1
    assert fallback_rc("hello world.") == 1
    assert fallback_rc("今日は順調です") == 1
    assert fallback_rc("あ" * 31 + "、進めます。") == 1

    valid_talk = "今日は順調です。"
    for rc, expected in ((1, 1), (2, 0), (0, 0)):
        stub = tmp_path / f"docich-rc{rc}"
        write_executable(stub, f"#!/usr/bin/env bash\nexit {rc}\n")
        res = run_bash(
            'source "$1"; _is_valid_comment_talk "$2"',
            quality,
            valid_talk,
            env=clean_env(DOCICH_BIN=str(stub), PATH="/usr/bin:/bin"),
        )
        assert res.returncode == expected, (rc, res.stderr)

    res = run_bash(
        'source "$1"; _is_valid_comment_talk "$2"',
        quality,
        "今日は順調です",
        env=clean_env(DOCICH_BIN=str(tmp_path / "docich-rc2"), PATH="/usr/bin:/bin"),
    )
    assert res.returncode == 1


def test_comment_runtime_policy_pure_contracts(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    policy = docich / "scripts" / "comment" / "comment_runtime_policy.sh"

    res = run_bash(
        """source "$1"
printf 'empty=%s\n' "$(_comment_debounce_uint "" 15 60)"
printf 'abc=%s\n' "$(_comment_debounce_uint abc 15 60)"
printf 'high=%s\n' "$(_comment_debounce_uint 999 15 60)"
printf 'middle=%s\n' "$(_comment_debounce_uint 45 15 60)"
printf 'twitch=%s\n' "$(_comment_debounce_outfile twitch)"
printf 'youtube=%s\n' "$(_comment_debounce_outfile youtube)"
printf 'kick=%s\n' "$(_comment_debounce_outfile kick)"
if _comment_debounce_outfile invalid >/dev/null; then printf 'invalid=0\n'; else printf 'invalid=1\n'; fi
""",
        policy,
        env=clean_env(YOUTUBE_CHAT_OUTFILE="tmp/yt-custom.txt", KICK_CHAT_OUTFILE="tmp/kick-custom.txt"),
    )
    assert res.returncode == 0, res.stderr
    values = dict(line.split("=", 1) for line in res.stdout.splitlines())
    assert values == {
        "empty": "15",
        "abc": "15",
        "high": "60",
        "middle": "45",
        "twitch": "tmp/twitch_comments.txt",
        "youtube": "tmp/yt-custom.txt",
        "kick": "tmp/kick-custom.txt",
        "invalid": "1",
    }

    batch = tmp_path / "batch.txt"
    batch.write_text("太郎: カードを引いた\n花子: 質問です\n", encoding="utf-8")
    source_text = (
        "太郎さん、こんにちは。\n\n"
        "花子様、こんばんは。\n\n"
        "同志太郎、確認済みです。\n\n"
        "みなさん、おはようございます。\n\n"
        "未知さん、変わりません。\n"
    )
    res = run_bash(
        'source "$1"; _comment_runtime_policy_repair_viewer_addresses "$2"',
        policy,
        batch,
        env=clean_env(),
        input_text=source_text,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout == (
        "同志太郎、こんにちは。\n\n"
        "同志花子、こんばんは。\n\n"
        "同志太郎、確認済みです。\n\n"
        "みなさん、おはようございます。\n\n"
        "未知さん、変わりません。\n"
    )

    def honorific_rc(text: str) -> int:
        res = run_bash(
            'source "$1"; _comment_runtime_policy_has_plain_honorific_address',
            policy,
            env=clean_env(),
            input_text=text,
        )
        return res.returncode

    assert honorific_rc("太郎さん、こんにちは。") == 0
    assert honorific_rc("同志太郎、こんにちは。") == 1
    assert honorific_rc("みなさん、こんにちは。") == 1

    contract_file = tmp_path / "contract.txt"
    script = """
_append_comment_reply_contract() { printf 'basecontract\n' >> "$1"; }
source "$1"
source "$1"
_append_comment_reply_contract "$2"
"""
    res = run_bash(script, policy, contract_file, env=clean_env())
    assert res.returncode == 0, res.stderr
    contract = contract_file.read_text(encoding="utf-8")
    assert contract.count("basecontract") == 1
    assert contract.count("【視聴者の呼称・連続カード通知の最終契約】") == 1


def test_comment_runtime_policy_card_burst_batch_limit(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    policy = docich / "scripts" / "comment" / "comment_runtime_policy.sh"
    pending = tmp_path / "pending.log"

    def burst_limit(rows: list[str]) -> str:
        pending.write_text("".join(f"{row}\n" for row in rows), encoding="utf-8")
        res = run_bash(
            'source "$1"; _comment_card_burst_batch_limit "$2" 10 15',
            policy,
            pending,
            env=clean_env(),
        )
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    def fullwidth_card(index: int, viewer: str = "alice") -> str:
        return f"DoCiAI: {viewer}が【レア】カード{index}を獲得しました（112種中{index}種所持）"

    def ascii_card(index: int, viewer: str = "alice") -> str:
        return f"DoCiAI: {viewer} が [コモン] カード{index} を獲得しました. Lv.1"

    assert burst_limit([fullwidth_card(index) for index in range(12)]) == "12"
    assert burst_limit([fullwidth_card(index) for index in range(16)]) == "15"
    assert burst_limit([f"viewer: 通常コメント{index}" for index in range(12)]) == "10"

    mixed_width = [fullwidth_card(index) for index in range(9)]
    mixed_width.extend(ascii_card(index) for index in range(9, 12))
    assert burst_limit(mixed_width) == "12"

    prefixed = [f"viewer: 通常コメント{index}" for index in range(9)]
    prefixed.extend(fullwidth_card(index) for index in range(9, 12))
    assert burst_limit(prefixed) == "12"

    interrupted = [fullwidth_card(index) for index in range(10)]
    interrupted.extend(["viewer: 割り込みコメント", fullwidth_card(11)])
    assert burst_limit(interrupted) == "10"

    other_viewer = [fullwidth_card(index) for index in range(10)]
    other_viewer.extend(fullwidth_card(index, viewer="bob") for index in range(10, 12))
    assert burst_limit(other_viewer) == "10"


def test_comment_runtime_policy_card_burst_debounce_max_is_selective(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    policy = docich / "scripts" / "comment" / "comment_runtime_policy.sh"
    batch = tmp_path / "batch.txt"

    def effective_max(rows: list[str]) -> str:
        batch.write_text("".join(f"{row}\n" for row in rows), encoding="utf-8")
        res = run_bash(
            'source "$1"; _comment_debounce_effective_max_wait "$2" 12 24',
            policy,
            batch,
            env=clean_env(),
        )
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    one_card = ["DoCiAI: aliceが【レア】カード1を獲得しました"]
    two_cards = [one_card[0], "DoCiAI: aliceが【レア】カード2を獲得しました"]
    assert effective_max(one_card) == "12"
    assert effective_max(two_cards) == "24"
    assert effective_max(["viewer: 通常1", "viewer: 通常2"]) == "12"
    assert effective_max([one_card[0], "viewer: 通常2"]) == "12"


def test_comment_runtime_policy_card_burst_after_fetch_rewrites_full_batch(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    real_helper = REPO_ROOT / "src" / "docich" / "comment" / "viewer_memory.py"
    fake_helper = docich / "src" / "docich" / "comment" / "viewer_memory.py"
    shutil.copy2(real_helper, fake_helper)
    policy = docich / "scripts" / "comment" / "comment_runtime_policy.sh"
    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    pending = chat_dir / "pending.log"
    outfile = tmp_path / "twitch_comments.txt"

    lines = [
        f"DoCiAI: aliceが【レア】カード{index}を獲得しました（112種中{index}種所持）"
        for index in range(12)
    ]
    rows = [
        f"id=m{index}\tuser-id=bot-id\tlogin=dociai\tdisplay=DoCiAI\tflags=trusted-card\t{line}"
        for index, line in enumerate(lines)
    ]
    pending.write_text("".join(f"{row}\n" for row in rows), encoding="utf-8")
    outfile.write_text("".join(f"{line}\n" for line in lines[:10]), encoding="utf-8")

    res = run_bash(
        'source "$1"; _comment_card_burst_after_fetch twitch "$2" "$3"',
        policy,
        outfile,
        chat_dir,
        env=clean_env(PYTHONDONTWRITEBYTECODE="1"),
    )
    assert res.returncode == 0, res.stderr
    expected_lines = [unicodedata.normalize("NFKC", line) for line in lines]
    assert outfile.read_text(encoding="utf-8").splitlines() == expected_lines

    metadata_path = Path(f"{outfile}.viewer_meta.jsonl")
    metadata = [json.loads(line) for line in metadata_path.read_text(encoding="utf-8").splitlines()]
    assert len(metadata) == 12
    assert [entry["line_index"] for entry in metadata] == list(range(12))
    assert [entry["message_id"] for entry in metadata] == [f"m{index}" for index in range(12)]
    assert [entry["line"] for entry in metadata] == expected_lines


def test_comment_lib_pure_contracts(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    comment = docich / "scripts" / "comment" / "comment.sh"
    lib = docich / "scripts" / "comment" / "comment_lib.sh"

    res = run_bash(
        """source "$1"
source "$2"
printf 'meta=%s\n' "$(_comment_meta_sidecar_path foo.txt)"
printf 'viewer=%s\n' "$(_comment_viewer_memory_sidecar_path foo.playing)"
printf 'fence=%s\n' "$(_comment_runtime_fence_path foo.txt)"
printf 'weather=%s\n' "$(_comment_weather_audio_sidecar_path foo.playing)"
printf 'txt_candidates:\n'
_comment_speaker_sidecar_candidates foo.txt
printf 'playing_candidates:\n'
_comment_speaker_sidecar_candidates foo.playing foo.txt
""",
        comment,
        lib,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    assert "meta=foo.meta.json" in lines
    assert "viewer=foo.viewer_memory.json" in lines
    assert "fence=foo.runtime_fence.json" in lines
    assert "weather=foo.weather_audio.json" in lines
    txt_index = lines.index("txt_candidates:")
    assert lines[txt_index + 1 : txt_index + 3] == ["foo.txt.speaker", "foo.speaker"]
    playing_index = lines.index("playing_candidates:")
    assert lines[playing_index + 1 : playing_index + 4] == [
        "foo.playing.speaker",
        "foo.speaker",
        "foo.txt.speaker",
    ]

    target = tmp_path / "voice.playing"
    (tmp_path / "voice.speaker").write_text(" 46 \n", encoding="utf-8")
    res = run_bash(
        'source "$1"; source "$2"; _comment_read_speaker_override "$3"',
        comment,
        lib,
        target,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout == "46"
    res = run_bash(
        'source "$1"; source "$2"; _comment_read_speaker_override "$3"',
        comment,
        lib,
        tmp_path / "missing.playing",
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 1

    meta_target = tmp_path / "context.txt"
    meta_target.write_text("本文\n", encoding="utf-8")
    (tmp_path / "context.meta.json").write_text(json.dumps({"contextLabel": "custom_label"}), encoding="utf-8")
    ranking_target = tmp_path / "x_soren91_ranking_comment.txt"
    midgame_target = tmp_path / "x_soren91_midgame_comment.txt"
    weather_target = tmp_path / "x_weather_audio_item.txt"
    for target_file in (ranking_target, midgame_target, weather_target):
        target_file.write_text("本文\n", encoding="utf-8")
    script = """source "$1"
source "$2"
printf 'meta_label=%s\n' "$(_comment_playback_context_label "$3")"
printf 'ranking_label=%s\n' "$(_comment_playback_context_label "$4")"
printf 'weather_label=%s\n' "$(_comment_playback_context_label "$5")"
if _comment_generation_debug_summary "$3" >/dev/null; then printf 'minimal_meta_summary=yes\n'; else printf 'minimal_meta_summary=no\n'; fi
"""
    res = run_bash(
        script,
        comment,
        lib,
        meta_target,
        ranking_target,
        weather_target,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0, res.stderr
    values = dict(line.split("=", 1) for line in res.stdout.splitlines())
    assert values["meta_label"] == "custom_label"
    assert values["ranking_label"] == "soren91:ranking_comment"
    assert values["weather_label"] == "weather_corner"
    assert values["minimal_meta_summary"] == "no"

    model_meta = tmp_path / "model.meta.json"
    model_meta.write_text(json.dumps({"model": "amd-api:DeepSeek-V4.1-Flash", "corner": "jiji-news"}), encoding="utf-8")
    model_target = tmp_path / "model.playing"
    model_target.write_text("本文\n", encoding="utf-8")
    res = run_bash(
        'source "$1"; source "$2"; _comment_generation_debug_summary "$3"',
        comment,
        lib,
        model_target,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0, res.stderr
    assert "model=amd-api:DeepSeek-V4.1-Flash" in res.stdout

    queue = tmp_path / "queue"
    queue.mkdir()
    ranking = queue / "z_soren91_ranking_comment.txt"
    midgame = queue / "a_soren91_midgame_comment.txt"
    other = queue / "b_other.txt"
    for target_file in (midgame, other, ranking):
        target_file.write_text("本文\n", encoding="utf-8")
    res = run_bash(
        'source "$1"; source "$2"; COMMENT_QUEUE_DIR="$3" _comment_queue_ordered_files',
        comment,
        lib,
        queue,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.splitlines() == [str(ranking), str(midgame), str(other)]

    old_file = tmp_path / "old.txt"
    old_file.write_text("old\n", encoding="utf-8")
    old_time = time.time() - 7200
    os.utime(old_file, (old_time, old_time))
    res = run_bash(
        'source "$1"; source "$2"; _comment_audio_ttl_expired "$3"',
        comment,
        lib,
        old_file,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 0
    res = run_bash(
        'source "$1"; source "$2"; COMMENT_AUDIO_ITEM_TTL_SEC=0 _comment_audio_ttl_expired "$3"',
        comment,
        lib,
        old_file,
        env=clean_env(PR15_OUTBOUND_LOG=str(tmp_path / "outbound.log")),
    )
    assert res.returncode == 1


def test_python_comment_helpers_run_from_other_cwd(tmp_path: Path) -> None:
    env = clean_env(PYTHONPATH="")
    for script in (
        REPO_ROOT / "src" / "docich" / "comment" / "viewer_memory.py",
        REPO_ROOT / "src" / "docich" / "comment" / "bilingual.py",
        REPO_ROOT / "scripts" / "comment" / "comment_semantic_quality.py",
    ):
        res = run_command(["python3", str(script), "--help"], cwd=tmp_path, env=env, timeout=10)
        assert res.returncode == 0, res.stderr
        assert "Traceback" not in res.stderr
        assert "ModuleNotFoundError" not in res.stderr

    fence = REPO_ROOT / "src" / "docich" / "runtime_audio_fence.py"
    for argv in (["python3", str(fence)], ["python3", str(fence), "encode", "not-json"]):
        res = run_command(argv, cwd=tmp_path, env=env, timeout=10)
        assert res.returncode == 75
        assert "Traceback" not in res.stderr

    prompt = tmp_path / "prompt.txt"
    prompt.write_text("【返信対象コメント（今回）】\n視聴者: 何位ですか？\n", encoding="utf-8")
    semantic = REPO_ROOT / "scripts" / "comment" / "comment_semantic_quality.py"
    res = run_command(
        ["python3", str(semantic), "--prompt-file", str(prompt)],
        cwd=tmp_path,
        env=env,
        input_text="今3位です。",
        timeout=10,
    )
    assert res.returncode == 0
    res = run_command(
        ["python3", str(semantic), "--prompt-file", str(prompt)],
        cwd=tmp_path,
        env=env,
        input_text="頑張ってください。",
        timeout=10,
    )
    assert res.returncode == 1

    metadata = tmp_path / "speech.meta.json"
    metadata.write_text(
        json.dumps(
            {
                "bilingual": True,
                "speech_segments": [
                    {"language": "en", "role": "reply", "text": "We are third."},
                    {"language": "ja", "role": "translation", "text": "今3位です。"},
                ],
            }
        ),
        encoding="utf-8",
    )
    res = run_command(
        ["python3", str(REPO_ROOT / "src" / "docich" / "comment" / "bilingual.py"), "has-speech", str(metadata)],
        cwd=tmp_path,
        env=env,
        timeout=10,
    )
    assert res.returncode == 0, res.stderr
    assert "Traceback" not in res.stderr
