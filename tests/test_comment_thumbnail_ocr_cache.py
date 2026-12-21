"""OCR cache for comment thumbnail context: key/TTL/fail-open and generate wiring."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMMENT_SH = ROOT / "scripts/comment/comment.sh"


def _split_nul(raw: bytes):
    assert raw.endswith(b"\0"), raw
    return raw[:-1].split(b"\0")


def _run_bash(script, args=(), *, env=None, bin_dir=None, cwd=None):
    base = dict(os.environ)
    base["PYTHONIOENCODING"] = "utf-8"
    base.setdefault("PYTHONUTF8", "1")
    for key in (
        "COMMENT_THUMBNAIL_OCR_CACHE_TTL_SEC",
        "COMMENT_THUMBNAIL_OCR_CACHE_FILE",
        "NODE_MODE",
        "NODE_LOG",
        "LOG_FILE",
        "PYTHON_LOG",
    ):
        base.pop(key, None)
    if bin_dir is not None:
        base["PATH"] = str(bin_dir) + os.pathsep + base.get("PATH", "")
    if env:
        base.update(env)
    return subprocess.run(
        ["bash", "-c", script, "test", *map(str, args)],
        cwd=cwd or ROOT,
        env=base,
        capture_output=True,
        timeout=60,
    )


def _write_node_stubs(bin_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    node = bin_dir / "node"
    node.write_text(
        """#!/bin/bash
if [ -n "${NODE_LOG:-}" ]; then
  printf '%s\\n' "$*" >> "$NODE_LOG"
fi
case "${NODE_MODE:-ok}" in
  ok) printf '%s' '{"lines":["画面A","盤面B"]}' ;;
  empty) : ;;
  bad-json) printf '%s' 'not json' ;;
  list-json) printf '%s' '[]' ;;
  fail) exit 1 ;;
  lines-empty) printf '%s' '{"lines":[]}' ;;
  *) printf '%s' '{"lines":["画面A","盤面B"]}' ;;
esac
""",
        encoding="utf-8",
    )
    node.chmod(0o755)
    timeout = bin_dir / "timeout"
    timeout.write_text('#!/bin/bash\nshift 2\nexec "$@"\n', encoding="utf-8")
    timeout.chmod(0o755)
    return bin_dir


def _write_curl_stub(bin_dir: Path) -> None:
    curl = bin_dir / "curl"
    curl.write_text(
        """#!/bin/bash
if [ -n "${CURL_LOG:-}" ]; then
  printf '%s\\n' "$*" >> "$CURL_LOG"
fi
out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$out" ] && printf 'IMAGEBYTES' > "$out"
exit 0
""",
        encoding="utf-8",
    )
    curl.chmod(0o755)


def _write_python_wrapper(bin_dir: Path, python_log: Path) -> None:
    real_python = shutil.which("python3") or sys.executable
    stub = bin_dir / "python3"
    stub.write_text(
        "#!/bin/bash\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(python_log))}\n"
        f"exec {shlex.quote(real_python)} \"$@\"\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)


def _make_image_and_script(tmp_path: Path):
    image = tmp_path / "thumb.jpg"
    image.write_bytes(b"image-bytes-v1")
    script = tmp_path / "ocr.mjs"
    script.write_text("// ocr v1\n", encoding="utf-8")
    return image, script


def _cache_key(image: Path, script: Path) -> str:
    image_hash = hashlib.sha256(image.read_bytes()).hexdigest()
    script_hash = hashlib.sha256(script.read_bytes()).hexdigest()
    return f"{image_hash}:{script_hash}"


def _seed_cache(cache_path: Path, image: Path, script: Path, context: str, ts) -> str:
    key = _cache_key(image, script)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"hash": key, "context": context, "ts": ts}, ensure_ascii=False),
        encoding="utf-8",
    )
    return key


CACHE_ONE_CALL_SCRIPT = r'''
set -eu
source "$COMMENT_SH"
log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
'''


def _run_cache_one(
    tmp_path: Path,
    image: Path,
    script: Path,
    cache: Path,
    *,
    ttl=None,
    node_mode: str = "ok",
    node_log: Path | None = None,
    log_file: Path | None = None,
    bin_dir: Path | None = None,
):
    bin_dir = bin_dir or _write_node_stubs(tmp_path / "bin")
    node_log = Path(node_log) if node_log is not None else tmp_path / "node.log"
    log_file = Path(log_file) if log_file is not None else tmp_path / "log.txt"
    env = {
        "COMMENT_SH": str(COMMENT_SH),
        "NODE_MODE": node_mode,
        "NODE_LOG": str(node_log),
        "LOG_FILE": str(log_file),
    }
    if ttl is not None:
        env["COMMENT_THUMBNAIL_OCR_CACHE_TTL_SEC"] = str(ttl)
    proc = _run_bash(CACHE_ONE_CALL_SCRIPT, (image, script, cache), env=env, bin_dir=bin_dir)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = _split_nul(proc.stdout)
    assert len(parts) == 1, parts
    return parts[0].decode("utf-8")


def test_ocr_cache_miss_then_hit_creates_parent_and_schema(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "missing" / "parent" / "cache.json"
    bin_dir = _write_node_stubs(tmp_path / "bin")
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"
    script_text = r'''
set -eu
source "$COMMENT_SH"
log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
'''
    proc = _run_bash(
        script_text,
        (image, script, cache),
        env={
            "COMMENT_SH": str(COMMENT_SH),
            "NODE_MODE": "ok",
            "NODE_LOG": str(node_log),
            "LOG_FILE": str(log_file),
        },
        bin_dir=bin_dir,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = [part.decode("utf-8") for part in _split_nul(proc.stdout)]
    assert parts == ["- 画面A\n- 盤面B", "- 画面A\n- 盤面B"]

    node_lines = node_log.read_text(encoding="utf-8").splitlines()
    assert len(node_lines) == 1

    log_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(log_lines) == 1
    assert "配信サムネイルOCRキャッシュヒット" in log_lines[0]

    assert cache.is_file()
    doc = json.loads(cache.read_text(encoding="utf-8"))
    assert set(doc) == {"hash", "context", "ts"}
    assert re.fullmatch(r"[0-9a-f]{64}:[0-9a-f]{64}", doc["hash"])
    assert doc["hash"] == _cache_key(image, script)
    assert doc["context"] == "- 画面A\n- 盤面B"
    assert isinstance(doc["ts"], int) and not isinstance(doc["ts"], bool)


def test_ocr_cache_seeded_hit_skips_node_and_json_formatting_python(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    _seed_cache(cache, image, script, "- seeded context", int(time.time()))
    bin_dir = _write_node_stubs(tmp_path / "bin")
    python_log = tmp_path / "python.log"
    _write_python_wrapper(bin_dir, python_log)
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"

    got = _run_cache_one(
        tmp_path,
        image,
        script,
        cache,
        node_log=node_log,
        log_file=log_file,
        bin_dir=bin_dir,
    )
    assert got == "- seeded context"
    assert not node_log.exists() or node_log.read_text(encoding="utf-8") == ""

    python_lines = python_log.read_text(encoding="utf-8").splitlines()
    assert python_lines
    for line in python_lines:
        assert "json.load(sys.stdin)" not in line
        assert not line.startswith("-c ")
    assert "配信サムネイルOCRキャッシュヒット" in log_file.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "label,ttl,ts_offset,expect_hit",
    [
        ("age_eq_ttl", 10, -10, False),
        ("age_lt_ttl", 1800, -10, True),
        ("future_ts", 1800, 100, False),
        ("bool_ts", 1800, None, False),
        ("ttl_abc_within_1800", "abc", -10, True),
        ("ttl_abc_beyond_1800", "abc", -3600, False),
    ],
)
def test_ocr_cache_ttl_boundaries_and_fallback(tmp_path, label, ttl, ts_offset, expect_hit):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    ts = True if ts_offset is None else int(time.time()) + ts_offset
    _seed_cache(cache, image, script, "- seeded", ts)
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"

    got = _run_cache_one(
        tmp_path,
        image,
        script,
        cache,
        ttl=ttl,
        node_mode="ok",
        node_log=node_log,
        log_file=log_file,
    )
    if expect_hit:
        assert got == "- seeded"
        assert not node_log.exists() or node_log.read_text(encoding="utf-8") == ""
        assert "配信サムネイルOCRキャッシュヒット" in log_file.read_text(encoding="utf-8")
    else:
        assert got == "- 画面A\n- 盤面B"
        assert len(node_log.read_text(encoding="utf-8").splitlines()) == 1
        assert not log_file.exists() or (
            "配信サムネイルOCRキャッシュヒット" not in log_file.read_text(encoding="utf-8")
        )


def test_ocr_cache_ttl_zero_skips_lookup_and_store(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    _seed_cache(cache, image, script, "- seeded", int(time.time()))
    original = cache.read_text(encoding="utf-8")
    node_log = tmp_path / "node.log"

    got = _run_cache_one(
        tmp_path,
        image,
        script,
        cache,
        ttl=0,
        node_log=node_log,
    )
    assert got == "- 画面A\n- 盤面B"
    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 1
    assert cache.read_text(encoding="utf-8") == original

    cache2 = tmp_path / "missing_cache.json"
    node_log2 = tmp_path / "node2.log"
    got2 = _run_cache_one(
        tmp_path,
        image,
        script,
        cache2,
        ttl=0,
        node_log=node_log2,
    )
    assert got2 == "- 画面A\n- 盤面B"
    assert len(node_log2.read_text(encoding="utf-8").splitlines()) == 1
    assert not cache2.exists()


def test_ocr_cache_key_changes_on_script_or_image_change(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    bin_dir = _write_node_stubs(tmp_path / "bin")
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"
    script_text = r'''
set -eu
source "$COMMENT_SH"
log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
k1=$(_comment_thumbnail_ocr_cache_key "$1" "$2")
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
c1="${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
printf '%s' '// changed script' >> "$2"
k2=$(_comment_thumbnail_ocr_cache_key "$1" "$2")
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
c2="${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
printf '%s' 'changed-image' >> "$1"
k3=$(_comment_thumbnail_ocr_cache_key "$1" "$2")
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
c3="${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
printf '%s\0%s\0%s\0%s\0%s\0%s\0' "$k1" "$k2" "$k3" "$c1" "$c2" "$c3"
'''
    proc = _run_bash(
        script_text,
        (image, script, cache),
        env={
            "COMMENT_SH": str(COMMENT_SH),
            "NODE_MODE": "ok",
            "NODE_LOG": str(node_log),
            "LOG_FILE": str(log_file),
        },
        bin_dir=bin_dir,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = [part.decode("utf-8") for part in _split_nul(proc.stdout)]
    assert len(parts) == 6
    k1, k2, k3, c1, c2, c3 = parts
    assert k1 != k2 and k2 != k3 and k1 != k3
    assert c1 == c2 == c3 == "- 画面A\n- 盤面B"
    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 3
    doc = json.loads(cache.read_text(encoding="utf-8"))
    assert doc["hash"] == k3


@pytest.mark.parametrize(
    "node_mode,expected_context,expect_cached",
    [
        ("empty", "（配信サムネイルOCR失敗）", False),
        ("bad-json", "", False),
        ("list-json", "", False),
        ("fail", "（配信サムネイルOCR失敗）", False),
        ("lines-empty", "（OCRで読める文字なし）", True),
    ],
)
def test_ocr_cache_failure_modes_not_cached_and_empty_lines_cached(
    tmp_path, node_mode, expected_context, expect_cached
):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"
    if node_mode == "lines-empty":
        bin_dir = _write_node_stubs(tmp_path / "bin")
        script_text = r'''
set -eu
source "$COMMENT_SH"
log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
'''
        proc = _run_bash(
            script_text,
            (image, script, cache),
            env={
                "COMMENT_SH": str(COMMENT_SH),
                "NODE_MODE": node_mode,
                "NODE_LOG": str(node_log),
                "LOG_FILE": str(log_file),
            },
            bin_dir=bin_dir,
        )
        assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
        parts = [part.decode("utf-8") for part in _split_nul(proc.stdout)]
        assert parts == [expected_context, expected_context]
    else:
        got = _run_cache_one(
            tmp_path,
            image,
            script,
            cache,
            node_mode=node_mode,
            node_log=node_log,
            log_file=log_file,
        )
        assert got == expected_context

    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 1
    if expect_cached:
        assert cache.is_file()
        doc = json.loads(cache.read_text(encoding="utf-8"))
        assert doc["context"] == expected_context
    else:
        assert not cache.exists()
    assert list(tmp_path.glob(".comment_thumbnail_ocr_cache.*")) == []


def test_ocr_cache_context_does_not_leak_between_consecutive_calls(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    _seed_cache(cache, image, script, "- seeded", int(time.time()))
    bin_dir = _write_node_stubs(tmp_path / "bin")
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"
    script_text = r'''
set -eu
source "$COMMENT_SH"
log() { printf '%s\n' "$*" >> "$LOG_FILE"; }
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
rm -f "$3"
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
export NODE_MODE=fail
_comment_run_thumbnail_ocr_cached "$1" "$2" "$3"
printf '%s\0' "${_COMMENT_THUMBNAIL_OCR_CONTEXT}"
'''
    proc = _run_bash(
        script_text,
        (image, script, cache),
        env={
            "COMMENT_SH": str(COMMENT_SH),
            "NODE_MODE": "bad-json",
            "NODE_LOG": str(node_log),
            "LOG_FILE": str(log_file),
        },
        bin_dir=bin_dir,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    parts = [part.decode("utf-8") for part in _split_nul(proc.stdout)]
    assert parts == ["- seeded", "", "（配信サムネイルOCR失敗）"]
    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 2


def test_ocr_cache_fail_open_on_corrupt_json(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    cache.write_text("{not-json", encoding="utf-8")
    node_log = tmp_path / "node.log"
    got = _run_cache_one(
        tmp_path,
        image,
        script,
        cache,
        node_mode="ok",
        node_log=node_log,
    )
    assert got == "- 画面A\n- 盤面B"
    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 1
    doc = json.loads(cache.read_text(encoding="utf-8"))
    assert set(doc) == {"hash", "context", "ts"}
    assert doc["context"] == "- 画面A\n- 盤面B"
    assert list(tmp_path.glob(".comment_thumbnail_ocr_cache.*")) == []


def test_ocr_cache_fail_open_when_cache_path_is_directory(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    cache = tmp_path / "cache.json"
    cache.mkdir()
    node_log = tmp_path / "node.log"
    got = _run_cache_one(
        tmp_path,
        image,
        script,
        cache,
        node_mode="ok",
        node_log=node_log,
    )
    assert got == "- 画面A\n- 盤面B"
    assert len(node_log.read_text(encoding="utf-8").splitlines()) == 1
    assert cache.is_dir()
    assert list(cache.iterdir()) == []
    assert list(tmp_path.rglob(".comment_thumbnail_ocr_cache.*")) == []


def test_ocr_cache_numeric_zero_ttl_variants_skip_cache(tmp_path):
    image, script = _make_image_and_script(tmp_path)
    for ttl_val in ("00", "+0", "-0", " 0 "):
        cache = tmp_path / f"cache_{ttl_val.strip()}.json"
        node_log = tmp_path / f"node_{ttl_val.strip()}.log"
        got = _run_cache_one(
            tmp_path,
            image,
            script,
            cache,
            ttl=ttl_val,
            node_mode="ok",
            node_log=node_log,
        )
        assert got == "- 画面A\n- 盤面B"
        assert not cache.exists(), f"ttl={ttl_val!r} should skip cache store"


GENERATE_HARNESS = r'''
source "$COMMENT_SH"
log(){ printf '%s\n' "$*" >> "$LOG_FILE"; }
_kill_comment_gen(){ :; }
_comment_failure_backoff_remaining(){ printf '0'; }
_filter_already_processed_comment_lines(){ printf '%s' "$1"; }
_comment_needs_thumbnail_context(){ return 0; }
_split_self_comment_batch(){ return 1; }
_comment_batch_metadata_path(){ printf '%s.meta' "$1"; }
_is_recent_comment_batch_processed(){ return 1; }
_is_comment_batch_inflight(){ return 1; }
_mark_comment_batch_inflight(){ :; }
_clear_comment_batch_inflight(){ :; }
_mark_comment_batch_processed(){ :; }
_record_processed_comment_lines(){ :; }
_has_processed_comment_line(){ return 1; }
_write_comment_gen_detail(){ :; }
_radio_past_topics_block(){ :; }
_broadcast_host_mode(){ printf main; }
_comment_game_profile(){ :; }
_comment_log_game_profile(){ :; }
_comment_profile_field(){ return 1; }
_build_comment_game_context(){ :; }
_build_comment_celebration_history_context(){ :; }
_build_self_chat_context(){ :; }
_build_recent_spoken_comment_context(){ :; }
_build_comment_viewer_memory_context(){ :; }
_build_comment_ops_context(){ :; }
_build_comment_followup_hints(){ :; }
_extract_structured_advice_from_comments(){ :; }
_read_advice_context_tail(){ :; }
_build_soviet_catchphrase_note(){ :; }
_classify_comments(){ printf '[]'; }
_apply_announcement_classification(){ printf '%s' "$1"; }
_comment_classification_english_count(){ printf '0'; }
_comment_category_allows_advice_append(){ return 0; }
_append_structured_strategy_advice_at_intake(){ :; }
_queue_stream_bug_reports_from_classification(){ :; }
_ingest_stream_bug_reports_redacted(){ :; }
_maybe_gc_redacted_diag_spool(){ :; }
_comment_special_corner_memo(){ :; }
_comment_profile_apply_persona(){ return 1; }
_my_pid(){ printf '%s' "$$"; }
disown(){ :; }
COMMENT_QUEUE_DIR=tmp/.comment_queue
COMMENT_GEN_STATE_FILE=tmp/state/generation
COMMENT_GEN_DETAIL_FILE=tmp/state/detail.json
COMMENT_BATCH_HISTORY_FILE=tmp/state/batch_history
COMMENT_BATCH_INFLIGHT_FILE=tmp/state/inflight
COMMENT_BATCH_DEDUP_TTL=900
COMMENT_PROCESSED_LINES_FILE=tmp/state/processed
COMMENT_PROCESSED_LINES_TTL=900
COMMENT_PROCESSED_LINES_MAX=4000
COMMENT_ADVICE_FILE=tmp/advice
COMMENT_SPOKEN_HISTORY_DIR=tmp/state/spoken
COMMENT_SPOKEN_HISTORY_MAX_FILES=20
COMMENT_CONTEXT_HISTORY_FILE=tmp/.viewer_chat/comment_context_history.log
ELOOP_LIB_DIR="$LIB_DIR"
COMMENT_THUMBNAIL_OCR_CACHE_FILE=tmp/state/comment_thumbnail_ocr_cache.json
generate_comment_response twitch
wait
generate_comment_response twitch
wait
'''


def test_generate_comment_response_twitch_uses_cache_and_keeps_queue_clean(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    for rel in ("tmp/.twitch_chat", "tmp/.comment_queue", "tmp/state", "tmp/.viewer_chat"):
        (work / rel).mkdir(parents=True, exist_ok=True)
    (work / "tmp/twitch_comments.txt").write_text("viewer1: 画面見て\n", encoding="utf-8")
    (work / "twitch_chat.sh").write_text(
        '#!/bin/bash\ncase "$1" in fetch) exit 0;; ack-batch) exit 0;; esac\n',
        encoding="utf-8",
    )
    (work / "twitch_chat.sh").chmod(0o755)
    lib_dir = tmp_path / "lib"
    (lib_dir / "soren91").mkdir(parents=True)
    (lib_dir / "soren91/result_screen_ocr.mjs").write_text("// stub\n", encoding="utf-8")
    bin_dir = _write_node_stubs(tmp_path / "bin")
    _write_curl_stub(bin_dir)
    node_log = tmp_path / "node.log"
    log_file = tmp_path / "log.txt"
    curl_log = tmp_path / "curl.log"
    (tmp_path / "home").mkdir()
    proc = _run_bash(
        GENERATE_HARNESS,
        env={
            "COMMENT_SH": str(COMMENT_SH),
            "LIB_DIR": str(lib_dir),
            "NODE_MODE": "ok",
            "NODE_LOG": str(node_log),
            "LOG_FILE": str(log_file),
            "CURL_LOG": str(curl_log),
            "HOME": str(tmp_path / "home"),
            "PYTHONPATH": str(ROOT / "src"),
        },
        bin_dir=bin_dir,
        cwd=work,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert b"command not found" not in proc.stderr

    node_lines = node_log.read_text(encoding="utf-8").splitlines()
    assert len(node_lines) == 1
    assert len(curl_log.read_text(encoding="utf-8").splitlines()) == 2

    log_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert sum("配信サムネイルOCRキャッシュヒット" in line for line in log_lines) == 1

    cache = work / "tmp/state/comment_thumbnail_ocr_cache.json"
    assert cache.is_file()
    doc = json.loads(cache.read_text(encoding="utf-8"))
    assert set(doc) == {"hash", "context", "ts"}
    assert doc["context"] == "- 画面A\n- 盤面B"

    queue_entries = [p.name for p in (work / "tmp/.comment_queue").iterdir()]
    assert "comment_thumbnail_ocr_cache.json" not in queue_entries
    assert not any("cache" in name.lower() for name in queue_entries), queue_entries
