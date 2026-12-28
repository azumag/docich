#!/bin/bash
# generate_status_overlay.sh - render show_status_g/status_dashboard as an OBS HTML overlay.
#
# Usage:
#   ./generate_status_overlay.sh once
#   ./generate_status_overlay.sh watch [interval_sec]
#   ./generate_status_overlay.sh start [interval_sec]
#   ./generate_status_overlay.sh stop
#   ./generate_status_overlay.sh ensure-obs [show|hide]

set -euo pipefail

# The implementation is owned by docich, while overlay state/producers remain
# in the caller's game runtime. Delegation shims export SOREN_ROOT; cd there
# before sourcing runtime config or writing pid/log/html files.
SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "generate_status_overlay: canonical script path unavailable" >&2
	exit 78
}
RUNTIME_ROOT_RAW="${SOREN_ROOT:-${ELOOP_LIB_DIR:-$SCRIPT_DIR}}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "generate_status_overlay: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || {
	echo "generate_status_overlay: SOREN_ROOT unavailable" >&2
	exit 78
}
ELOOP_LIB_DIR="$RUNTIME_ROOT"
SOREN_ROOT="$RUNTIME_ROOT"
export ELOOP_LIB_DIR SOREN_ROOT

source lib/broadcast_yield.sh 2>/dev/null || true

[ -f .env ] && set -a && . ./.env && set +a

# shellcheck source=/dev/null
source ./eloop_lib.sh

mode="${1:-once}"
interval="${2:-2}"
case "$interval" in
''|*[!0-9]*) interval=2 ;;
esac
(( interval < 1 )) && interval=1

out_file="${STATUS_OVERLAY_HTML_FILE:-tmp/state/status_overlay.html}"
width="${STATUS_OVERLAY_WIDTH:-560}"
height="${STATUS_OVERLAY_HEIGHT:-820}"
pid_file="tmp/state/status_overlay_watch.pid"
log_file="tmp/debug/status_overlay.log"
tmux_session="soren_status_overlay"

render_once() {
	# broadcast yield (ADR 0009 §5.2): バックグラウンド中は描画をスキップ。
	if broadcast_yield_active 2>/dev/null; then
		broadcast_yield_audit "generate_status_overlay" "render_suppressed"
		return 0
	fi
	mkdir -p "$(dirname "$out_file")"
	local raw=""
	raw=$(python3 - <<'PYRENDER' 2>/dev/null || true
import os
os.environ['HIDE_STATUS_DASHBOARD_OBSERVER_SECTION'] = '1'
import status_dashboard
from lib.overlay_machine_rows import install_machine_row_preservation
install_machine_row_preservation(status_dashboard)
print(status_dashboard.render_dashboard_text())
PYRENDER
)
	STATUS_OVERLAY_RAW="$raw" python3 - "$out_file" "$width" "$height" <<'PY'
import html
import os
import re
import sys
import tempfile
import time

from lib.overlay_text import normalize_overlay_text
from lib.overlay_dashboard_cards import dashboard_css, render_game_dashboard

out_file, width, height = sys.argv[1:4]
raw = normalize_overlay_text(os.environ.get("STATUS_OVERLAY_RAW", ""))
csi_re = re.compile(r"\x1b\[([0-?]*)([ -/]*)([@-~])")
palette = {
    "0": "",
    "1": "font-weight:700",
    "2": "opacity:.68",
    "31": "color:#ef4444",
    "32": "color:#22c55e",
    "33": "color:#facc15",
    "34": "color:#38bdf8",
    "35": "color:#c084fc",
    "36": "color:#22d3ee",
    "37": "color:#f8fafc",
    "90": "color:#94a3b8",
    "91": "color:#f87171",
    "92": "color:#4ade80",
    "93": "color:#fde047",
    "94": "color:#60a5fa",
    "95": "color:#e879f9",
    "96": "color:#67e8f9",
    "97": "color:#ffffff",
    "38;5;33": "color:#38bdf8",
    "38;5;34": "color:#22c55e",
    "38;5;37": "color:#22d3ee",
    "38;5;46": "color:#4ade80",
    "38;5;82": "color:#22c55e",
    "38;5;118": "color:#86efac",
    "38;5;154": "color:#a3e635",
    "38;5;196": "color:#ef4444",
    "38;5;202": "color:#f97316",
    "38;5;208": "color:#fb923c",
    "38;5;214": "color:#f59e0b",
    "38;5;220": "color:#facc15",
    "38;5;226": "color:#fde047",
    "38;5;190": "color:#bef264",
    "38;5;245": "color:#94a3b8",
    "38;5;255": "color:#f8fafc",
}

def ansi_to_html(text):
    out = []
    stack = []
    pos = 0
    for match in csi_re.finditer(text):
        out.append(html.escape(text[pos:match.start()]))
        final = match.group(3)
        code = match.group(1) or "0"
        if final != "m":
            pos = match.end()
            continue
        if code == "0":
            while stack:
                out.append("</span>")
                stack.pop()
        else:
            style = palette.get(code)
            if style:
                out.append(f'<span style="{style}">')
                stack.append("span")
        pos = match.end()
    out.append(html.escape(text[pos:]))
    while stack:
        out.append("</span>")
        stack.pop()
    return "".join(out)

def overlay_refresh_seconds():
    try:
        return max(1, int(os.environ.get("STATUS_OVERLAY_REFRESH_SEC", "2") or 2))
    except (TypeError, ValueError):
        return 2

def hide_header_box(text):
    """ヘッダーの枠だけを画面から隠す (テキストは残す)。

    このファイル (tmp/state/status_overlay.html) は 3 役を兼ねている:
      1. 配信画面の STATS パネル (見える部分)
      2. 配信上部 4 枠ヘッダーの供給元 — overlays/direct_broadcast_overlay.html の
         selectedSummaryLines() が <pre> のテキストから SOREN/OBS / A/B: /
         Recent30: / Strategy: を正規表現で拾う
      3. サイドバーの feed 行
    パネルから消すために status_dashboard 側を絞ると 2 も道連れになり、上部
    ヘッダーから A/B 進捗が消える (2026-09-10 に往復させた原因)。テキストは
    そのまま残し、見た目だけ隠す。

    "SOREN/" を含む行が属する枠 (┌ … └) を対象にする。
    """
    lines = text.split("\n")
    head = next((i for i, line in enumerate(lines) if "SOREN/" in line), None)
    if head is None:
        return None
    start = head
    while start > 0 and "\u250c" not in lines[start]:
        # An unboxed corner heading follows a *closed* AI-backoff box.
        # Crossing its bottom border would hide the corner's stats/timeline
        # all the way to the chart's own bottom border.
        if "\u2514" in lines[start]:
            return None
        start -= 1
    if "\u250c" not in lines[start]:
        return None
    end = head
    while end < len(lines) - 1 and "\u2514" not in lines[end]:
        end += 1
    if "\u2514" not in lines[end]:
        return None
    return start, end


raw_body = raw.rstrip() or "status_dashboard.py returned no output"
span = hide_header_box(raw_body)
if span:
    lines = raw_body.split("\n")
    start, end = span
    body = "".join((
        '<span class="rail-only">',
        ansi_to_html("\n".join(lines[start:end + 1])),
        "</span>\n",
        ansi_to_html("\n".join(lines[:start] + lines[end + 1:])),
    ))
else:
    body = ansi_to_html(raw_body)
cards_css = dashboard_css()
game_cards = render_game_dashboard(raw_body)
visible = game_cards or f'<pre class="fallback-pre">{body}</pre>'
generated = time.strftime("%H:%M:%S")
doc = f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="{overlay_refresh_seconds()}">
<style>
html, body {{
  margin: 0;
  width: {html.escape(width)}px;
  height: {html.escape(height)}px;
  overflow: hidden;
  background: rgba(0, 0, 0, 0);
}}
.frame {{
  box-sizing: border-box;
  width: {html.escape(width)}px;
  height: {html.escape(height)}px;
  padding: 10px 10px 8px;
  color: #e5f7ff;
  background: linear-gradient(180deg, rgba(2, 8, 23, .92), rgba(3, 7, 18, .88));
  border: 1px solid rgba(56, 189, 248, .28);
  border-radius: 8px;
  box-shadow: inset 0 0 0 1px rgba(255,255,255,.04);
}}
.meta {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 5px;
  font: 700 13px/1.15 ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  color: #bae6fd;
  letter-spacing: 0;
}}
.meta span:last-child {{
  color: #94a3b8;
  font-weight: 600;
}}
.rail-only {{
  /* 上部 4 枠ヘッダーがテキストとして拾うためだけの行。画面には出さない。 */
  display: none;
}}
{cards_css}
.broadcast-card {{ height: calc(100% - 34px); padding: 15px; }}
.metric-grid {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
.metric-value {{ font-size:25px; line-height:28px; }}
.card-title {{ font-size:22px; line-height:25px; }}
.source-pre {{ display:none !important; }}
</style>
</head>
<body>
<div class="frame">
  <div class="meta"><span>GAME PERFORMANCE</span><span>{html.escape(generated)}</span></div>
  <pre class="source-pre">{body}</pre>
  {visible}
</div>
</body>
</html>
"""
os.makedirs(os.path.dirname(out_file) or ".", exist_ok=True)
fd, tmp = tempfile.mkstemp(prefix=".status_overlay.", suffix=".html", dir=os.path.dirname(out_file) or ".")
with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(doc)
os.replace(tmp, out_file)
PY
	chmod 644 "$out_file" 2>/dev/null || true
	printf 'generated:%s\n' "$out_file"
}

case "$mode" in
once)
	render_once
	;;
watch)
	while true; do
		render_once >/dev/null 2>&1 || true
		sleep "$interval"
	done
	;;
start)
	mkdir -p "$(dirname "$pid_file")"
	mkdir -p "$(dirname "$log_file")"
	if command -v tmux >/dev/null 2>&1; then
		if tmux has-session -t "$tmux_session" 2>/dev/null; then
			old_pid=$(tmux display-message -p -t "$tmux_session" "#{pane_pid}" 2>/dev/null || true)
			printf '%s\n' "$old_pid" >"$pid_file"
			printf 'running:%s\n' "$old_pid"
			exit 0
		fi
		tmux_cwd="$(printf '%q' "$RUNTIME_ROOT")"
		tmux_script="$(printf '%q' "$SCRIPT_DIR/generate_status_overlay.sh")"
		tmux_log_file="$(printf '%q' "$log_file")"
		tmux new-session -d -s "$tmux_session" "cd $tmux_cwd && exec $tmux_script watch $interval >> $tmux_log_file 2>&1"
		sleep 1
		if tmux has-session -t "$tmux_session" 2>/dev/null; then
			new_pid=$(tmux display-message -p -t "$tmux_session" "#{pane_pid}" 2>/dev/null || true)
			printf '%s\n' "$new_pid" >"$pid_file"
			printf 'started:%s\n' "$new_pid"
			exit 0
		fi
		printf 'tmux-start-failed:fallback-nohup\n' >>"$log_file"
	fi
	if [ -f "$pid_file" ]; then
		old_pid=$(cat "$pid_file" 2>/dev/null || true)
		case "$old_pid" in
		''|*[!0-9]*) ;;
		*)
			if kill -0 "$old_pid" 2>/dev/null; then
				printf 'running:%s\n' "$old_pid"
				exit 0
			fi
			;;
		esac
	fi
	nohup "$0" watch "$interval" >"$log_file" 2>&1 &
	new_pid=$!
	printf '%s\n' "$new_pid" >"$pid_file"
	printf 'started:%s\n' "$new_pid"
	;;
stop)
	if command -v tmux >/dev/null 2>&1; then
		tmux kill-session -t "$tmux_session" 2>/dev/null || true
	fi
	if [ -f "$pid_file" ]; then
		old_pid=$(cat "$pid_file" 2>/dev/null || true)
		case "$old_pid" in
		''|*[!0-9]*) ;;
		*) kill "$old_pid" 2>/dev/null || true ;;
		esac
		rm -f "$pid_file"
	fi
	printf 'stopped\n'
	;;
ensure-obs)
	render_once >/dev/null
	visibility="${2:-show}"
	case "$visibility" in show|hide) ;; *) visibility=show ;; esac
	;;
*)
	echo "usage: $0 once|watch [interval_sec]|start [interval_sec]|stop|ensure-obs [show|hide]" >&2
	exit 2
	;;
esac
