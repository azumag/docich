#!/usr/bin/env bash
set -euo pipefail

# Fixed owner-only operator action: queue one merged-PR report sentence for the
# VM audio-worker.  Unlike speak_audio_worker.sh this returns as soon as the
# queue write is published.  A merge report is fire-and-forget: a backlogged
# audio queue must not turn a successful enqueue into a failed workflow run.
TEXT_B64="${TEXT_B64:-}"
PR_META_B64="${PR_META_B64:-}"
[[ "$TEXT_B64" =~ ^[A-Za-z0-9+/]+={0,2}$ ]] || { echo 'invalid text encoding' >&2; exit 64; }
(( ${#TEXT_B64} <= 4096 )) || { echo 'text too long' >&2; exit 64; }

soren_root=/home/ubuntu/soren
[[ -r "$soren_root/lib/outbound_queue.sh" && -r "$soren_root/workers/audio_worker.sh" ]] \
  || { echo 'soren audio runtime missing' >&2; exit 65; }

# Re-validate on the VM: decodes as UTF-8, one line, 1..240 chars, no
# control/invisible characters.  Prints the text only to the pipe below.
text="$(printf '%s' "$TEXT_B64" | python3 -c '
import base64, sys, unicodedata
t = base64.b64decode(sys.stdin.read(), validate=True).decode("utf-8")
ok = 0 < len(t) <= 240 and t == t.strip() and not any(unicodedata.category(c)[0] == "C" for c in t)
sys.stdout.write(t) if ok else sys.exit(1)
')" || { echo 'invalid text' >&2; exit 64; }

# Fail closed when no audio_worker is alive: a queued file nobody consumes
# would otherwise be spoken unexpectedly later.
pid_file="$soren_root/tmp/state/audio_worker.pid"
pid="$(tr -d '[:space:]' < "$pid_file" 2>/dev/null || true)"
[[ "$pid" =~ ^[1-9][0-9]*$ ]] && kill -0 "$pid" 2>/dev/null \
  && [[ "$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)" == *workers/audio_worker.sh* ]] \
  || { echo 'audio_worker is not running' >&2; exit 66; }

cd "$soren_root"
set +u
# shellcheck source=/dev/null
source lib/outbound_queue.sh
set -u
nonce="$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
[[ "$nonce" =~ ^[0-9a-f]{16}$ ]] || { echo 'nonce unavailable' >&2; exit 1; }
# Source becomes a filename component; the fixed prefix identifies automatic
# merge reports.  TTL 0 lets a deliberate re-run speak the same line again.
COMMENT_AUDIO_DEDUP_TTL_SEC=0 enqueue_audio_text "$text" "pr_merge_report.$nonce" \
  || { echo 'enqueue failed; nothing was queued' >&2; exit 1; }

# Best-effort merge-history write for the comment responder.  The payload is
# re-validated on the VM, deduplicated by repo+number, rotated to 50 rows and
# atomically replaced; history failure never turns a queued audio report into
# a failed workflow.
if [[ -n "$PR_META_B64" ]]; then
  if [[ "$PR_META_B64" =~ ^[A-Za-z0-9+/]+={0,2}$ ]] && (( ${#PR_META_B64} <= 4096 )); then
    PR_META_B64="$PR_META_B64" \
    DOCICH_RECENT_MERGED_PRS_FILE="${DOCICH_RECENT_MERGED_PRS_FILE:-$soren_root/tmp/state/recent_merged_prs.jsonl}" \
    python3 - <<'PY' || echo 'pr metadata was not recorded' >&2
import base64
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata

try:
    raw = base64.b64decode(os.environ.get('PR_META_B64', ''), validate=True)
    if len(raw) > 4096:
        raise ValueError('metadata too large')
    data = json.loads(raw.decode('utf-8'))
    required = {'repo', 'number', 'title', 'merged_at', 'audio_text'}
    if not isinstance(data, dict) or set(data) != required:
        raise ValueError('schema')
    if not isinstance(data['repo'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', data['repo']):
        raise ValueError('repo')
    number = data['number']
    if not isinstance(number, int) or isinstance(number, bool) or not (1 <= number <= 999999999):
        raise ValueError('number')
    limits = {'title': 160, 'merged_at': 64, 'audio_text': 240}
    for key, limit in limits.items():
        value = data[key]
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError(key)
        if any(unicodedata.category(ch)[0] == 'C' for ch in value):
            raise ValueError(key)
    datetime.fromisoformat(data['merged_at'].replace('Z', '+00:00'))

    path = Path(os.environ['DOCICH_RECENT_MERGED_PRS_FILE'])
    rows = []
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (isinstance(row, dict) and isinstance(row.get('repo'), str)
                    and isinstance(row.get('number'), int) and not isinstance(row.get('number'), bool)):
                rows.append({key: row.get(key) for key in required})
    rows = [row for row in rows
            if not (row.get('repo') == data['repo'] and row.get('number') == number)]
    rows.append(data)
    rows = rows[-50:]

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            for row in rows:
                out.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
except Exception:
    raise SystemExit(1)
PY
  else
    echo 'invalid pr metadata encoding' >&2
  fi
fi
echo 'merge report queued for audio_worker'
