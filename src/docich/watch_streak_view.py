"""Read-only, loopback-only 連続視聴ランキング presentation.

This is the display half of the watch-streak ranking corner. It never writes
the ledger, never talks to Twitch and never starts anything: the chat worker
records watch-streak observations through ``watch_streak_leaderboard`` and this
page only projects the stored ranking to the broadcast frame.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import time
import unicodedata
import uuid

from .watch_streak_leaderboard import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    WatchStreakError,
    board as leaderboard_board,
)

DEFAULT_PORT = 8814
VIEW_NAME = "watch-streak-view"
MAX_NAME_CHARS = 24
MAX_LIMIT_BOUND = MAX_LIMIT

HTML = r'''<!doctype html>
<html lang="ja" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>連続視聴ランキング</title>
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#0b1017;color:#f2f5f8;font-family:"Noto Sans CJK JP","Yu Gothic",sans-serif}
#stage{position:absolute;width:960px;height:540px;transform-origin:top left;padding:12px 22px 12px;background:radial-gradient(ellipse at 30% 20%,#1b2a3c 0,#101823 58%,#0a0f15 100%);overflow:hidden}
header{height:58px;display:flex;align-items:flex-end;justify-content:space-between;border-bottom:1px solid #2c3d50;padding-bottom:5px}
h1{font-size:28px;line-height:1.05;letter-spacing:.06em;margin:0;font-weight:800}.eyebrow{font-size:8px;letter-spacing:.3em;color:#7fb4c9;display:block;margin-bottom:1px}
.sub{font-size:11px;color:#a9b8c6;margin-top:1px}.tags{display:flex;gap:6px;align-items:center}.tag{border:1px solid #3c5a70;background:#12202e;color:#9fd3dc;padding:4px 8px;border-radius:99px;font-size:10px;letter-spacing:.04em;white-space:nowrap}
#status-line{height:22px;display:flex;align-items:center;justify-content:space-between;color:#93a8b8;font-size:11px;white-space:nowrap;overflow:hidden}.dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:#63d0ac;margin-right:6px}
#board{height:calc(100% - 100px);border:1px solid #263a4c;border-radius:10px;background:linear-gradient(150deg,#13213199,#0d1620cc);overflow:hidden}
table{width:100%;border-collapse:collapse;table-layout:fixed}
thead th{background:#13202d;color:#8ea6b6;font-size:10px;letter-spacing:.1em;font-weight:600;text-align:left;padding:6px 10px;border-bottom:1px solid #263a4c;white-space:nowrap;overflow:hidden}
tbody td{padding:6px 10px;border-bottom:1px solid #1b2937;font-size:17px;line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
tbody tr:nth-child(1) td{background:linear-gradient(90deg,#3a2f12aa,#13202d00)}
tbody tr:nth-child(2) td{background:linear-gradient(90deg,#26313caa,#13202d00)}
tbody tr:nth-child(3) td{background:linear-gradient(90deg,#2b2420aa,#13202d00)}
.rank{width:72px;font-weight:800;color:#ffd67a;font-size:20px}.name{width:auto;font-weight:700}.streak{width:180px;color:#9ff0c8;font-weight:750;text-align:right}
#empty{padding:38px 20px;text-align:center;color:#9fb0bf;font-size:18px;line-height:1.7}
#unavailable{position:absolute;inset:0;z-index:5;display:flex;align-items:center;justify-content:center;background:#0b1017ee;color:#f0d9ad;text-align:center;font-size:20px;line-height:1.7;padding:40px}
#unavailable[hidden]{display:none}
#footer{position:absolute;left:22px;right:22px;bottom:5px;color:#6d8494;font-size:9px;line-height:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
</style>
<div id="stage">
<header>
<div><span class="eyebrow">WATCH STREAK RANKING</span><h1>連続視聴ランキング</h1><div class="sub">視聴者の連続視聴記録</div></div>
<div class="tags"><span class="tag">Twitch 視聴記録</span></div>
</header>
<div id="status-line"><span><i class="dot"></i><span id="state">記録を確認中</span></span><span id="totals"></span></div>
<section id="board">
<table><thead><tr><th class="rank">順位</th><th class="name">表示名</th><th class="streak">連続視聴</th></tr></thead><tbody id="rows"></tbody></table>
<div id="empty" hidden>連続視聴の記録がまだありません</div>
</section>
<div id="footer">出典：Twitchチャットの視聴記録（watch-streak）／ 記録された連続視聴回数の上位ランキング</div>
</div>
<div id="unavailable" hidden>連続視聴の記録を確認できないため休止中</div>
<script>
'use strict';
function fit(){const el=document.getElementById('stage');const s=Math.min(innerWidth/960,innerHeight/540);el.style.transform=`scale(${s})`;el.style.left=`${(innerWidth-960*s)/2}px`;el.style.top=`${(innerHeight-540*s)/2}px`;}
addEventListener('resize',fit);fit();
function showUnavailable(on){document.getElementById('unavailable').hidden=!on;}
function render(data){
 document.getElementById('state').textContent='記録済みの連続視聴ランキング';
 document.getElementById('totals').textContent=`記録 ${data.viewers} 名`;
 const body=document.getElementById('rows');body.replaceChildren();
 for(const row of data.ranking){
  const tr=document.createElement('tr');
  const cells=[[String(row.rank),'rank'],[row.user_name,'name'],[`${row.streak}連続`,'streak']];
  for(const [text,className] of cells){const td=document.createElement('td');td.className=className;td.textContent=text;tr.append(td);}
  body.append(tr);
 }
 document.getElementById('empty').hidden=data.ranking.length>0;
 showUnavailable(false);
}
// The ranking is a public, slowly changing projection.  One loopback or
// ledger-read hiccup should not blank the whole frame for a single poll, but
// an unavailable ledger must still fail closed instead of presenting an
// indefinitely stale ranking as current.  Keep the last successfully rendered
// board visible for a short bounded window while the status line says it is
// being reconfirmed.
let lastGoodAt=null;
function pollFailure(){
 document.getElementById('state').textContent='記録を再確認中';
 if(lastGoodAt===null||performance.now()-lastGoodAt>5000)showUnavailable(true);
}
async function poll(){
 try{
  const response=await fetch('/api/watch-streak',{cache:'no-store',signal:AbortSignal.timeout(2500)});
  if(!response.ok)throw new Error('unavailable');
  const data=await response.json();
  if(data.ok!==true||!Array.isArray(data.ranking))throw new Error('invalid');
  render(data);
  lastGoodAt=performance.now();
 }catch(_){pollFailure();}
}
poll();setInterval(poll,2000);
</script></html>'''


class WatchStreakViewError(ValueError):
    """The view request or the ledger projection violates a fixed bound."""


def _int_bound(value, low: int, high: int, what: str) -> int:
    if type(value) is not int or isinstance(value, bool) or not low <= value <= high:
        raise WatchStreakViewError(f"invalid {what}")
    return value


def display_name(value: str) -> str:
    """One bounded, control-free display string for the broadcast frame."""
    text = unicodedata.normalize("NFC", str(value))
    text = "".join(
        " " if ch.isspace() else ch
        for ch in text
        if not unicodedata.category(ch).startswith("C")
    )
    text = " ".join(text.split())
    return text[:MAX_NAME_CHARS] or "（表示名なし）"


def board(state_dir, *, limit: int = DEFAULT_LIMIT, clock=time.time) -> dict:
    """Project the recorded watch-streak leaderboard to the broadcast payload."""
    limit = _int_bound(limit, 1, MAX_LIMIT_BOUND, "limit")
    data = leaderboard_board(state_dir, limit=limit, clock=clock)
    rows = [
        {
            "rank": row["rank"],
            "user_name": display_name(row["user_name"]),
            "streak": row["streak"],
        }
        for row in data.get("ranking", [])
    ]
    return {
        "ok": True,
        "updated_at": data["updated_at"],
        "viewers": data["viewers"],
        "limit": limit,
        "ranking": rows,
    }


def handler_for(state_dir, runtime_id: str = "preview", *, generation=None,
                lease_id=None, limit: int = DEFAULT_LIMIT, clock=time.time):
    state_dir = Path(state_dir)
    if not isinstance(runtime_id, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", runtime_id) is None:
        raise WatchStreakViewError("invalid runtime id")
    if generation is not None and (type(generation) is not int or generation < 1):
        raise WatchStreakViewError("invalid generation")
    if lease_id is not None:
        try:
            if not isinstance(lease_id, str) or str(uuid.UUID(lease_id)) != lease_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise WatchStreakViewError("invalid lease id") from None
    limit = _int_bound(limit, 1, MAX_LIMIT_BOUND, "limit")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass  # never log request paths or viewer identities

        def reply(self, status: int, body: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            port = self.server.server_port
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                self.reply(403, b"forbidden", "text/plain; charset=utf-8")
                return
            if self.path in {"/", "/broadcast"}:
                self.reply(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if self.path != "/api/watch-streak":
                self.reply(404, b"not found", "text/plain; charset=utf-8")
                return
            try:
                data = board(state_dir, limit=limit, clock=clock)
            except (OSError, WatchStreakError, WatchStreakViewError):
                data, status = {"ok": False, "reason": "leaderboard-unavailable"}, 503
            else:
                status = 200
            data.update(runtime_id=runtime_id, generation=generation, lease_id=lease_id)
            self.reply(
                status,
                json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

    return Handler


def serve(state_dir, *, port: int = DEFAULT_PORT, runtime_id: str = "preview",
          generation=None, lease_id=None, limit: int = DEFAULT_LIMIT) -> None:
    if type(port) is not int or isinstance(port, bool) or not 1024 <= port <= 65535:
        raise WatchStreakViewError("invalid port")
    # No --host switch: the listener can never bind publicly by configuration.
    with ThreadingHTTPServer(
        ("127.0.0.1", port),
        handler_for(state_dir, runtime_id, generation=generation, lease_id=lease_id,
                    limit=limit),
    ) as server:
        server.serve_forever(poll_interval=0.2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="連続視聴ランキングの読み取り専用画面")
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--runtime-id", default="preview")
    parser.add_argument("--generation", type=int)
    parser.add_argument("--lease-id")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args(argv)
    try:
        serve(args.state_dir, port=args.port, runtime_id=args.runtime_id,
              generation=args.generation, lease_id=args.lease_id, limit=args.limit)
    except (OSError, WatchStreakError, WatchStreakViewError):
        print(json.dumps({"ok": False, "reason": "view-unavailable"}))
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
