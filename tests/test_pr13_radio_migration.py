"""Contract and regression tests for ADR 0006 PR 13 (radio scripts & worker migration)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time


REPO_ROOT = Path(__file__).resolve().parent.parent
RADIO_SCRIPTS_DIR = REPO_ROOT / "scripts" / "radio"
POLL_WAIT = REPO_ROOT / "lib" / "poll_wait.sh"

RADIO_FILE_NAMES = [
    "radio_worker.sh",
    "radio_celebration.sh",
    "radio_corners.sh",
    "radio_engine.sh",
    "radio_factcheck.sh",
    "direct_generate.sh",
    "radio_news.sh",
    "radio_news_context.sh",
    "radio_news_priority.sh",
    "radio_persona.sh",
    "radio_quality.sh",
    "radio_state.sh",
    "radio_themes.sh",
    "fetch_radio_grounding.py",
    "news_material.py",
]
RADIO_SHELL_NAMES = [name for name in RADIO_FILE_NAMES if name.endswith(".sh")]
RADIO_CANONICAL_LIB_NAMES = [
    "sports_filter.py",
    "news_topic_filter.py",
    "news_filter.py",
    "news_priority.py",
    "fetch_google_headlines.py",
    "jiji_breaking_archive.py",
    "radio_theme_history.py",
    "radio_parser.py",
    "radio_mixed_language.py",
    "radio_game_context.py",
    "fetch_news.py",
    "fetch_market.py",
]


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
    }
    env.update(extra)
    return env


def run_bash(
    script: str,
    *args: object,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 15,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script, "_", *[str(arg) for arg in args]],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def make_fake_docich(tmp_path: Path) -> Path:
    """Copy the migrated canonical radio tree and install recording stubs beside it."""
    docich = tmp_path / "docich"
    radio_dir = docich / "scripts" / "radio"
    radio_dir.mkdir(parents=True, exist_ok=True)
    for name in RADIO_FILE_NAMES:
        shutil.copy2(RADIO_SCRIPTS_DIR / name, radio_dir / name)

    lib_dir = docich / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(POLL_WAIT, lib_dir / "poll_wait.sh")
    for name in RADIO_CANONICAL_LIB_NAMES:
        shutil.copy2(REPO_ROOT / "lib" / name, lib_dir / name)

    write_executable(
        docich / "scripts" / "audio" / "say_enqueue.sh",
        """#!/usr/bin/env bash
{
  printf 'DOCICH\n'
  printf 'ARGS'
  for arg in "$@"; do printf '|%s' "$arg"; done
  printf '\n'
  printf 'SAY_CONTEXT_LABEL=%s\n' "${SAY_CONTEXT_LABEL-}"
  printf 'SAY_DISABLE_COMMENT_YIELD=%s\n' "${SAY_DISABLE_COMMENT_YIELD-}"
  printf 'PWD=%s\n' "$PWD"
} >> "${PR13_SAY_LOG:?PR13_SAY_LOG is required}"
exit 0
""",
    )

    decoy = """#!/usr/bin/env python3
import os
with open(os.environ.get('PR13_PY_LOG', '/dev/null'), 'a', encoding='utf-8') as fh:
    fh.write('WRONG\\n')
"""
    scripts_lib = docich / "scripts" / "lib"
    scripts_lib.mkdir(parents=True, exist_ok=True)
    (scripts_lib / "news_priority.py").write_text(decoy, encoding="utf-8")
    (scripts_lib / "radio_mixed_language.py").write_text(decoy, encoding="utf-8")
    return docich


def make_fake_soren(tmp_path: Path) -> Path:
    soren = tmp_path / "soren"
    (soren / "logs").mkdir(parents=True, exist_ok=True)
    write_executable(
        soren / "say_enqueue.sh",
        """#!/usr/bin/env bash
printf 'WRONG\n' >> "${PR13_SAY_LOG:?PR13_SAY_LOG is required}"
exit 0
""",
    )
    return soren


def make_caller(tmp_path: Path) -> Path:
    caller = tmp_path / "caller"
    caller.mkdir(parents=True, exist_ok=True)
    return caller


def write_python_recorder(path: Path, tag: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "import os\n"
        "with open(os.environ['PR13_PY_LOG'], 'a', encoding='utf-8') as fh:\n"
        f"    fh.write({tag!r} + '\\n')\n"
        "print('picked')\n",
        encoding="utf-8",
    )


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    res = subprocess.run(
        ["ps", "-p", str(pid), "-o", "stat="],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return False
    return not res.stdout.strip().startswith("Z")


def run_worker(
    worker: Path,
    caller: Path,
    env: dict[str, str],
    heartbeat_file: Path | None = None,
    pid_holder: list[int] | None = None,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.Popen(
        ["bash", str(worker)],
        cwd=caller,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if pid_holder is not None:
        pid_holder.append(proc.pid)
    try:
        stdout, stderr = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise AssertionError("radio worker did not finish within 30 seconds")

    if heartbeat_file is not None and heartbeat_file.exists():
        heartbeat_text = heartbeat_file.read_text(encoding="utf-8").strip()
        if heartbeat_text.isdigit():
            heartbeat_pid = int(heartbeat_text)
            deadline = time.monotonic() + 5
            while process_alive(heartbeat_pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            if process_alive(heartbeat_pid):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise AssertionError(f"heartbeat process survived worker cleanup: {heartbeat_pid}")
    return subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)


def read_marker(marker: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in marker.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            result[key] = value
    return result


def extract_runtime_source_signature() -> str:
    lines = (RADIO_SCRIPTS_DIR / "radio_worker.sh").read_text(encoding="utf-8").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("_runtime_source_signature() {"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("}"))
    return "".join(lines[start : end + 1])


def test_migrated_radio_files_pass_syntax_checks_and_exec_bits(tmp_path: Path) -> None:
    for name in RADIO_SHELL_NAMES:
        script = RADIO_SCRIPTS_DIR / name
        assert script.is_file(), f"missing migrated script: {script}"
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, res.stderr

    cache_dir = tmp_path / "pycache"
    env = clean_env(PYTHONPYCACHEPREFIX=str(cache_dir))
    res = subprocess.run(
        [
            "python3", "-m", "py_compile",
            str(RADIO_SCRIPTS_DIR / "fetch_radio_grounding.py"),
            *[str(REPO_ROOT / "lib" / name) for name in RADIO_CANONICAL_LIB_NAMES],
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    for name in RADIO_FILE_NAMES:
        mode = (RADIO_SCRIPTS_DIR / name).stat().st_mode
        if name in {"radio_worker.sh", "radio_state.sh"}:
            assert mode & 0o111, f"{name} must be executable"
        else:
            assert not mode & 0o111, f"{name} must not be executable"


def test_radio_libs_derive_docich_root_from_own_location_without_export(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    stale = tmp_path / "stale"
    for name in (
        "radio_state.sh", "radio_corners.sh", "radio_factcheck.sh", "radio_themes.sh",
        "radio_news.sh", "radio_news_priority.sh", "radio_persona.sh",
    ):
        script = docich / "scripts" / "radio" / name
        res = run_bash(
            'source "$1"; printf "%s\n" "$_RADIO_DOCICH_ROOT"; env',
            script,
            env=clean_env(DOCICH_ROOT=str(stale)),
        )
        assert res.returncode == 0, res.stderr
        lines = res.stdout.splitlines()
        assert lines, "missing _RADIO_DOCICH_ROOT output"
        assert os.path.realpath(lines[0]) == os.path.realpath(docich)
        assert not any(line.startswith("_RADIO_DOCICH_ROOT=") for line in lines[1:])


def test_radio_state_play_priority_calls_docich_say_enqueue_not_soren_copy(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    say_log = tmp_path / "say.log"
    audio_file = tmp_path / "talk.wav"
    audio_file.write_bytes(b"wav")
    script = """
source "$1"
log() { :; }
_radio_voicevox_speaker_override() { :; }
_interrupt_current_audio_playback() { :; }
_radio_generation_debug_summary() { :; }
_radio_set_state() { :; }
_refresh_radio_intro_for_playback_file() { :; }
RADIO_SAY_RATE=1
_play_priority_audio_file "$2" theme
"""
    res = run_bash(
        script,
        docich / "scripts" / "radio" / "radio_state.sh",
        audio_file,
        cwd=soren,
        env=clean_env(PR13_SAY_LOG=str(say_log)),
    )
    assert res.returncode == 0, res.stderr
    log_text = say_log.read_text(encoding="utf-8")
    assert "WRONG" not in log_text
    assert log_text.count("DOCICH\n") == 1
    assert f"ARGS|{audio_file}|1|0\n" in log_text
    assert "SAY_CONTEXT_LABEL=radio:theme\n" in log_text
    assert "SAY_DISABLE_COMMENT_YIELD=1\n" in log_text


def test_radio_scripts_have_no_legacy_say_or_grounding_paths() -> None:
    shell_texts = {
        path.name: path.read_text(encoding="utf-8")
        for path in RADIO_SCRIPTS_DIR.glob("*.sh")
    }
    for name, text in shell_texts.items():
        assert "./say_enqueue.sh" not in text, name
        assert "$ELOOP_LIB_DIR/fetch_radio_grounding.py" not in text, name

    state = shell_texts["radio_state.sh"]
    assert state.count('"$_RADIO_DOCICH_ROOT/scripts/audio/say_enqueue.sh"') == 4
    for name in ("radio_corners.sh", "radio_factcheck.sh", "radio_themes.sh"):
        assert shell_texts[name].count('"$_RADIO_DOCICH_ROOT/scripts/radio/fetch_radio_grounding.py"') == 1
    assert "pgrep -fc 'say_enqueue.sh'" in state

    corners = shell_texts["radio_corners.sh"]
    assert '"$_RADIO_DOCICH_ROOT/lib/news_filter.py"' in corners
    assert corners.count('"$_RADIO_DOCICH_ROOT/lib/jiji_breaking_archive.py"') == 1
    assert '_append_jiji_breaking_archive' in corners
    assert corners.count('"$_RADIO_DOCICH_ROOT/lib/fetch_google_headlines.py"') == 1
    assert '_fetch_google_headlines' in corners
    assert '"$ELOOP_LIB_DIR/lib/news_filter.py"' not in corners
    assert '"$ELOOP_LIB_DIR/lib/fetch_google_headlines.py"' not in corners
    assert '"$ELOOP_LIB_DIR/lib/jiji_breaking_archive.py"' not in corners
    assert '"$ELOOP_LIB_DIR/lib/radio_theme_history.py"' not in shell_texts["radio_themes.sh"]
    assert '"$ELOOP_LIB_DIR/lib/radio_theme_history.py"' not in shell_texts["radio_persona.sh"]
    assert '"$_RADIO_DOCICH_ROOT/lib/news_priority.py"' in shell_texts["radio_news_priority.sh"]
    engine = shell_texts["radio_engine.sh"]
    assert '"$_RADIO_ENGINE_DOCICH_ROOT/lib/radio_parser.py"' in engine
    assert 'printf \'%s/lib/radio_mixed_language.py\' "$_RADIO_ENGINE_DOCICH_ROOT"' in engine
    assert '"$_RADIO_ENGINE_DOCICH_ROOT/lib/radio_game_context.py"' in engine
    assert '"${ELOOP_LIB_DIR:-.}/lib/radio_parser.py"' not in engine
    assert '"${ELOOP_LIB_DIR:-.}/lib/radio_game_context.py"' not in engine
    assert '"$root"' not in engine[engine.index("_radio_mixed_language_helper()"):engine.index("_radio_mixed_language_spans()")]


def test_filter_unread_news_loads_canonical_docich_helpers(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    caller = make_caller(tmp_path)
    marker = tmp_path / "helper-marker"
    history = caller / "tmp" / "history"
    history.mkdir(parents=True)
    for name in ("read", "keys", "topics", "urls", "jiji-urls"):
        (tmp_path / name).write_text("", encoding="utf-8")

    def write_helper(name: str, tag: str, body: str) -> None:
        (docich / "lib" / name).write_text(
            "import os\n"
            f"open(os.environ['PR13_MARKER'], 'a', encoding='utf-8').write({tag!r} + '\\n')\n"
            + body,
            encoding="utf-8",
        )

    write_helper("sports_filter.py", "sports", "def is_sports_title(title):\n    return False\n")
    write_helper(
        "news_topic_filter.py", "topic",
        "def is_low_value_news_title(title):\n    return False\n"
        "def is_public_interest_news_title(title):\n    return True\n"
        "def is_uncontextualized_tragedy(title, body=''):\n    return False\n",
    )
    write_helper(
        "news_filter.py", "filter",
        "def event_dedup_enabled():\n    return False\n"
        "def event_tokens(title):\n    return set()\n"
        "def generic_tokens(titles):\n    return frozenset()\n"
        "def same_event(a, b, generic=frozenset()):\n    return False\n",
    )

    script = """
source "$1"
PAST_NEWS_READ="$2/read"
PAST_NEWS_READ_KEYS="$2/keys"
PAST_NEWS_TOPIC_KEYS="$2/topics"
PAST_NEWS_URL_HASHES="$2/urls"
PAST_JIJI_URL_HASHES="$2/jiji-urls"
TMP_HISTORY_DIR=tmp/history
printf '' | _filter_unread_news_blocks
"""
    res = run_bash(
        script,
        docich / "scripts" / "radio" / "radio_news.sh",
        tmp_path,
        cwd=caller,
        env=clean_env(PR13_MARKER=str(marker), ELOOP_LIB_DIR=str(tmp_path / "missing-soren")),
    )
    assert res.returncode == 0, res.stderr
    assert marker.read_text(encoding="utf-8").splitlines() == ["sports", "topic", "filter"]


def test_news_priority_and_mixed_language_use_docich_regardless_of_soren_root(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = make_caller(tmp_path)
    priority = docich / "scripts" / "radio" / "radio_news_priority.sh"
    engine = docich / "scripts" / "radio" / "radio_engine.sh"
    script = """
case "$3" in
  soren)
    export SOREN_ROOT="$4"
    unset ELOOP_LIB_DIR
    ;;
  pwd)
    unset SOREN_ROOT ELOOP_LIB_DIR
    ;;
  custom)
    export SOREN_ROOT="$4"
    export ELOOP_LIB_DIR="$5"
    ;;
esac
source "$1"
source "$2"
PAST_NEWS_READ_SOURCES='dummy-sources'
PAST_NEWS_READ='dummy-read'
_random_pick_news_block blocks >/dev/null
pick_rc=$?
helper="$(_radio_mixed_language_helper)"
printf 'pick_rc=%s\nhelper=%s\n' "$pick_rc" "$helper"
"""

    def run_case(mode: str, root: Path, tag: str) -> None:
        write_python_recorder(root / "lib" / "news_priority.py", tag)
        write_python_recorder(docich / "lib" / "news_priority.py", f"DOCICH-{tag}")
        (root / "lib" / "radio_mixed_language.py").write_text("# decoy\n", encoding="utf-8")
        py_log = tmp_path / f"py-{tag}.log"
        res = run_bash(
            script,
            priority,
            engine,
            mode,
            soren,
            root,
            cwd=caller if mode != "pwd" else root,
            env=clean_env(PR13_PY_LOG=str(py_log)),
        )
        assert res.returncode == 0, res.stderr
        lines = dict(line.split("=", 1) for line in res.stdout.strip().splitlines())
        assert lines["pick_rc"] == "0"
        assert os.path.realpath(lines["helper"]) == os.path.realpath(docich / "lib" / "radio_mixed_language.py")
        log_text = py_log.read_text(encoding="utf-8")
        assert f"DOCICH-{tag}" in log_text
        assert tag not in log_text.replace(f"DOCICH-{tag}", "")
        assert "WRONG" not in log_text

    run_case("soren", soren, "SOREN")

    fallback = tmp_path / "fallback"
    fallback.mkdir()
    write_python_recorder(fallback / "lib" / "news_priority.py", "FALLBACK")
    write_python_recorder(docich / "lib" / "news_priority.py", "DOCICH-FALLBACK")
    (fallback / "lib" / "radio_mixed_language.py").write_text("# decoy\n", encoding="utf-8")
    py_log = tmp_path / "py-FALLBACK.log"
    res = run_bash(
        script,
        priority,
        engine,
        "pwd",
        soren,
        fallback,
        cwd=fallback,
        env=clean_env(PR13_PY_LOG=str(py_log)),
    )
    assert res.returncode == 0, res.stderr
    lines = dict(line.split("=", 1) for line in res.stdout.strip().splitlines())
    assert lines["pick_rc"] == "0"
    assert os.path.realpath(lines["helper"]) == os.path.realpath(docich / "lib" / "radio_mixed_language.py")
    fallback_log = py_log.read_text(encoding="utf-8")
    assert "DOCICH-FALLBACK" in fallback_log
    assert "FALLBACK" not in fallback_log.replace("DOCICH-FALLBACK", "")
    assert "WRONG" not in fallback_log

    custom = tmp_path / "custom"
    custom.mkdir()
    run_case("custom", custom, "CUSTOM")


def test_radio_worker_exits_78_when_soren_root_is_missing(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    caller = make_caller(tmp_path)
    missing = tmp_path / "missing-soren"
    env = clean_env(SOREN_ROOT=str(missing), DOCICH_ROOT=str(tmp_path / "stale"))
    res = run_worker(docich / "scripts" / "radio" / "radio_worker.sh", caller, env)
    assert res.returncode == 78
    assert "SOREN_ROOT" in res.stderr
    assert not (caller / "tmp").exists()


def test_radio_worker_exits_78_when_eloop_lib_is_missing(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = make_caller(tmp_path)
    env = clean_env(SOREN_ROOT=str(soren), DOCICH_ROOT=str(tmp_path / "stale"))
    res = run_worker(docich / "scripts" / "radio" / "radio_worker.sh", caller, env)
    assert res.returncode == 78
    assert "eloop_lib.sh" in res.stderr
    assert not (soren / "tmp" / "state" / "radio_worker.pid").exists()
    assert not (caller / "tmp").exists()


def test_radio_worker_exits_78_when_eloop_lib_source_fails(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = make_caller(tmp_path)
    marker = tmp_path / "eloop-marker"
    (soren / "eloop_lib.sh").write_text(
        'printf "sourced\\n" > "$PR13_ELOOP_MARKER"\nreturn 1\n',
        encoding="utf-8",
    )
    env = clean_env(
        SOREN_ROOT=str(soren),
        DOCICH_ROOT=str(tmp_path / "stale"),
        PR13_ELOOP_MARKER=str(marker),
    )
    res = run_worker(docich / "scripts" / "radio" / "radio_worker.sh", caller, env)
    assert res.returncode == 78
    assert "読込に失敗" in res.stderr
    assert marker.read_text(encoding="utf-8") == "sourced\n"
    assert not (soren / "tmp" / "state" / "radio_worker.pid").exists()


def test_radio_worker_normalises_relative_soren_root_before_loading_eloop_lib(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    marker = tmp_path / "relative-root-marker"
    # Record the SOREN_ROOT seen by eloop_lib.sh, then fail so the worker stops
    # before it creates a pid file or starts its loop.
    (soren / "eloop_lib.sh").write_text(
        'printf "%s\\n" "$SOREN_ROOT" > "$PR13_ELOOP_MARKER"\nreturn 1\n',
        encoding="utf-8",
    )
    env = clean_env(SOREN_ROOT="soren", PR13_ELOOP_MARKER=str(marker))
    # cwd is tmp_path, so the relative SOREN_ROOT names the fake soren tree.
    res = run_worker(docich / "scripts" / "radio" / "radio_worker.sh", tmp_path, env)
    assert res.returncode == 78
    assert "読込に失敗" in res.stderr, res.stderr
    assert "読めません" not in res.stderr
    seen = marker.read_text(encoding="utf-8").strip()
    assert os.path.isabs(seen), seen
    assert os.path.realpath(seen) == os.path.realpath(soren)
    assert not (soren / "tmp" / "state" / "radio_worker.pid").exists()


def test_radio_worker_runs_in_soren_root_reads_env_and_cleans_up_heartbeat(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    caller = make_caller(tmp_path)
    marker = tmp_path / "worker-marker"
    heartbeat_file = tmp_path / "heartbeat-pid"
    (soren / ".env").write_text("PR13_TEST_ENV_VALUE=from-soren-env\n", encoding="utf-8")
    (soren / "eloop_lib.sh").write_text(
        """GAME_COUNT_FILE=game_count.txt
log() { :; }
_last_score() { echo 0; }
process_external_audio_triggers() { :; }
schedule_nonessential_audio_jobs() {
  {
    printf 'cwd=%s\n' "$PWD"
    printf 'env=%s\n' "${PR13_TEST_ENV_VALUE-}"
    printf 'pidfile=%s\n' "$(cat tmp/state/radio_worker.pid 2>/dev/null)"
    printf 'heartbeat=%s\n' "${_HEARTBEAT_PID-}"
  } > "$PR13_MARKER"
  printf '%s\n' "${_HEARTBEAT_PID-}" > "$PR13_HEARTBEAT_FILE"
  touch tmp/stop
}
""",
        encoding="utf-8",
    )
    env = clean_env(
        SOREN_ROOT=str(soren),
        DOCICH_ROOT=str(tmp_path / "stale"),
        RADIO_WORKER_INTERVAL="1",
        RADIO_WORKER_STOP_POLL_SEC="1",
        WORKER_PID_HEARTBEAT_INTERVAL="1",
        PR13_MARKER=str(marker),
        PR13_HEARTBEAT_FILE=str(heartbeat_file),
    )
    pid_holder: list[int] = []
    res = run_worker(
        docich / "scripts" / "radio" / "radio_worker.sh",
        caller,
        env,
        heartbeat_file=heartbeat_file,
        pid_holder=pid_holder,
    )
    assert res.returncode == 0, res.stderr
    values = read_marker(marker)
    assert os.path.realpath(values["cwd"]) == os.path.realpath(soren)
    assert values["env"] == "from-soren-env"
    assert pid_holder, "worker pid was not recorded"
    assert values["pidfile"] == str(pid_holder[0])
    assert values["heartbeat"].isdigit()
    assert not (soren / "tmp" / "state" / "radio_worker.pid").exists()
    invocation = (soren / "tmp" / "state" / ".last_scheduler_invocation").read_text(encoding="utf-8").strip()
    assert invocation.isdigit()
    assert not (caller / "tmp").exists()


def test_runtime_source_signature_tracks_docich_radio_and_lib_regular_files(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    (soren / "eloop_lib.sh").write_text("# fixture eloop\n", encoding="utf-8")
    (soren / "broadcast").mkdir(exist_ok=True)
    (soren / "broadcast" / "sample.sh").write_text("# soren broadcast v1\n", encoding="utf-8")
    (docich / "scripts" / "radio" / "sample.sh").write_text("# docich radio v1\n", encoding="utf-8")
    (docich / "lib" / "sample.sh").write_text("# docich lib v1\n", encoding="utf-8")

    function_text = extract_runtime_source_signature()

    def signature() -> str:
        res = run_bash(
            'eval "$1"; _runtime_source_signature',
            function_text,
            cwd=soren,
            env=clean_env(_RADIO_DOCICH_ROOT=str(docich)),
        )
        assert res.returncode == 0, res.stderr
        assert res.stdout.strip()
        return res.stdout.strip()

    watched_files = [
        docich / "scripts" / "radio" / "sample.sh",
        docich / "lib" / "sample.sh",
        soren / "eloop_lib.sh",
        soren / "broadcast" / "sample.sh",
    ]
    for target in watched_files:
        original = target.read_text(encoding="utf-8")
        before = signature()
        target.write_text(original + "# changed\n", encoding="utf-8")
        changed = signature()
        assert changed != before, f"signature did not track {target}"
        target.write_text(original, encoding="utf-8")
        assert signature() == before, f"same content must keep the same signature for {target}"

    outside = tmp_path / "outside-scan-target.sh"
    outside.write_text("# outside v1\n", encoding="utf-8")
    link = docich / "scripts" / "radio" / "linked.sh"
    link.symlink_to(outside)
    before = signature()
    outside.write_text("# outside v2\n", encoding="utf-8")
    assert signature() == before


def test_radio_state_pure_helpers(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    state = docich / "scripts" / "radio" / "radio_state.sh"

    def generation_id_valid(value: str) -> bool:
        res = run_bash('source "$1"; _radio_generation_id_valid "$2"', state, value, env=clean_env())
        return res.returncode == 0

    for value in ("rg0-1-2", "rg123-456-789"):
        assert generation_id_valid(value), value
    for value in ("", "rg1-2", "RG1-2-3", "rg1-2-3x", "xrg1-2-3"):
        assert not generation_id_valid(value), value

    def call_helper(name: str, target: str) -> str:
        res = run_bash('source "$1"; "$2" "$3"', state, name, target, env=clean_env())
        assert res.returncode == 0, res.stderr
        return res.stdout

    for target, base in (
        ("radio_1.playing", "radio_1"),
        ("radio_1.txt", "radio_1"),
        ("radio_1", "radio_1"),
    ):
        assert call_helper("_radio_audio_base_path", target) == base
        assert call_helper("_radio_ready_wav_path", target) == f"{base}.ready.wav"
        assert call_helper("_radio_history_sidecar_path", target) == f"{base}.history"
        assert call_helper("_radio_meta_sidecar_path", target) == f"{base}.meta.json"

    text_file = tmp_path / "hash-target.txt"
    payload = "ハッシュ対象です。\n".encode("utf-8")
    text_file.write_bytes(payload)
    res = run_bash('source "$1"; _radio_text_hash "$2"', state, text_file, env=clean_env())
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == hashlib.sha256(payload).hexdigest()
    res = run_bash('source "$1"; _radio_text_hash "$2"', state, tmp_path / "missing.txt", env=clean_env())
    assert res.returncode != 0


def test_radio_deferred_queue_count_uses_soren_root_default_queue(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    soren = make_fake_soren(tmp_path)
    state = docich / "scripts" / "radio" / "radio_state.sh"
    queue = soren / "tmp" / ".radio_deferred_queue"
    (queue / "sub").mkdir(parents=True)
    for name in ("radio_1_1_theme_1.txt", "radio_2_2_news_2.txt", "other.txt"):
        (queue / name).write_text("本文\n", encoding="utf-8")
    for name in (
        "radio_1_1_theme_1.ready.wav",
        "radio_1_1_theme_1.history",
        "radio_2_2_news_2.meta.json",
    ):
        (queue / name).write_text("sidecar\n", encoding="utf-8")
    (queue / "sub" / "radio_3_3_theme_3.txt").write_text("本文\n", encoding="utf-8")

    res = run_bash('source "$1"; _radio_deferred_queue_count', state, cwd=soren, env=clean_env())
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "2"

    shutil.rmtree(queue)
    res = run_bash('source "$1"; _radio_deferred_queue_count', state, cwd=soren, env=clean_env())
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "0"


def test_radio_quality_check_disabled_short_skipped_and_non_japanese(tmp_path: Path) -> None:
    docich = make_fake_docich(tmp_path)
    quality = docich / "scripts" / "radio" / "radio_quality.sh"

    def check(text: str, corner: str = "", extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = clean_env(**(extra_env or {}))
        return run_bash(
            'source "$1"; _radio_quality_check "$2" "${3:-}"',
            quality,
            text,
            corner,
            cwd=tmp_path,
            env=env,
        )

    long_english = (
        "This is a long English radio report with several distinct words and enough detail "
        "to remain clearly non Japanese for the language ratio check. "
    ) * 3

    res = check(long_english, "theme", {"RADIO_QUALITY_CHECK_ENABLED": "0"})
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "OK"

    res = check("短い本文です。", "theme")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "OK"

    res = check(long_english, "news", {"RADIO_QUALITY_SKIP_CORNERS": "news,jiji"})
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "OK"

    res = check(long_english, "theme")
    assert res.returncode == 1
    assert res.stdout.strip() == "FAIL:wrong_language"

    japanese = (
        "今日は配信の進行を落ち着いて確認しています。"
        "画面の見え方は自然です。"
        "次の話題にも無理なく進めます。"
        "音声の間もちょうど良い状態です。"
        "最後まで分かりやすく伝えます。"
    )
    res = check(japanese, "theme")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "OK"


def test_radio_worker_records_every_scheduler_invocation_separately() -> None:
    text = (RADIO_SCRIPTS_DIR / "radio_worker.sh").read_text(encoding="utf-8")
    assert "_LAST_SCHEDULER_INVOCATION_FILE" in text
    helper_start = text.index("_run_audio_scheduler() {")
    helper_end = text.index("\n}\n", helper_start)
    helper = text[helper_start:helper_end]
    assert "printf '%s\\n' \"$invoked_at\"" in helper
    assert "schedule_nonessential_audio_jobs" in helper
    iteration_start = text.index("_run_iteration() {")
    iteration = text[iteration_start:]
    assert iteration.count('_run_audio_scheduler "$current_game_num" "$score"') == 2
    assert 'schedule_nonessential_audio_jobs "$current_game_num"' not in iteration


def test_radio_worker_static_header_contract() -> None:
    text = (RADIO_SCRIPTS_DIR / "radio_worker.sh").read_text(encoding="utf-8")
    assert not re.search(r"(?m)^\s*umask\b", text)
    assert re.search(r"_RADIO_DOCICH_ROOT=.*BASH_SOURCE", text)
    assert "export _RADIO_DOCICH_ROOT" not in text
    assert "$DOCICH_ROOT" not in text
    assert "${DOCICH_ROOT" not in text

    radio_source_lines = [
        line
        for line in text.splitlines()
        if re.match(r"\s*source\s+", line) and re.search(r"(?:^|/)radio_[^/]*\.sh", line)
    ]
    assert radio_source_lines == []
    assert text.count('source "$SOREN_ROOT/eloop_lib.sh" 2>/dev/null') == 2
