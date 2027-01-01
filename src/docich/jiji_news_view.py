"""Read-only loopback slide view for the 時事ニュースコーナー.

The view renders one briefing payload produced by ``jiji_news_briefing``. It does
not regenerate news or mutate state. The corner narration owns
``active_slide_index`` through ``jiji_news_progress.json`` when audio sync is
available; standalone previews use a fixed client-side fallback cadence.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import uuid

from .jiji_news_briefing import TITLE, validate_briefing_payload, JijiNewsBriefingError

VIEW_NAME = "jiji-news-view"
DEFAULT_PORT = 8813
PROGRESS_FILENAME = "jiji_news_progress.json"
MAX_PAYLOAD_BYTES = 192 * 1024
MAX_PROGRESS_BYTES = 4096
FALLBACK_SLIDE_SECONDS = 9

HTML = r'''<!doctype html>
<html lang="ja" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>時事ニュースコーナー</title>
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#070b12;color:#eef4fb;font-family:"Noto Sans CJK JP","Yu Gothic",sans-serif}
#stage{position:absolute;width:960px;height:540px;transform-origin:top left;overflow:hidden;background:linear-gradient(145deg,#07101e 0,#101827 52%,#170f19 100%)}
#stage:before{content:"";position:absolute;inset:0;background:radial-gradient(circle at 78% 12%,rgba(43,118,164,.22),transparent 32%),linear-gradient(90deg,rgba(255,255,255,.025) 1px,transparent 1px);background-size:auto,48px 48px;pointer-events:none}
header{position:relative;height:58px;display:flex;align-items:center;justify-content:space-between;padding:10px 22px 8px;border-bottom:1px solid rgba(141,184,214,.35)}
h1{font-size:22px;line-height:1;margin:0;letter-spacing:.05em;color:#f2d28a}.eyebrow{display:block;font-size:9px;letter-spacing:.32em;color:#79b8d8;margin-bottom:3px}
/* 右上端 x>=744,y<=120 は PiP 予約枠（1280x720 の 256x144@(992,16) に相当）。
   進捗ドット・バッジ・タイトルをその手前に収める（ADR 0009 §5.4 セーフエリア）。 */
#progress{display:flex;align-items:center;gap:6px;margin-right:260px}.dot{width:9px;height:9px;border-radius:50%;background:#243346;border:1px solid #42536b}.dot.on{background:#f2d28a;border-color:#f2d28a;box-shadow:0 0 8px #f2d28a88}
#slide{position:absolute;left:44px;right:44px;top:86px;bottom:54px;display:flex;flex-direction:column}
#badge{align-self:flex-start;flex-shrink:0;border:1px solid #d8ad59;background:rgba(216,173,89,.12);color:#f2d28a;padding:4px 12px;border-radius:99px;font-size:13px;font-weight:700;letter-spacing:.1em;max-width:690px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* タイトルは常に1行（折り返しで高さが増えると末尾の要点が固定ステージ外に
   見切れるため、長い見出しは省略記号で切る）。overflow:hidden は flex の
   自動最小高を 0 にするため flex-shrink:0 で縦潰れも防ぐ。 */
#title{flex-shrink:0;font-size:34px;line-height:1.28;font-weight:850;margin:14px 0 4px;color:#f5f8fc;text-shadow:0 2px 8px #000;max-width:690px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#topic{flex-shrink:0;font-size:14px;line-height:1.5;color:#94bed4;min-height:22px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
/* bullets は縮退可能領域: 本文が長いときは末尾の項目を切り詰めて要点
   (#highlight) を 540px ステージ内に残す（要点の欠落より軽い退化）。
   min-height:0 で flex の自動最小高を解除し overflow:hidden で切る。 */
#bullets{margin:16px 0 0;padding:0;list-style:none;display:grid;gap:10px;max-width:790px;min-height:0;overflow:hidden}
#bullets li{position:relative;padding:8px 12px 8px 34px;border-left:3px solid #4f9ec3;background:rgba(16,30,48,.72);border-radius:0 8px 8px 0;font-size:19px;line-height:1.45;color:#e7eef7}
#bullets li:before{content:"";position:absolute;left:13px;top:18px;width:8px;height:8px;border-radius:50%;background:#f2d28a}
#highlight{margin-top:auto;flex-shrink:0;border:1px solid rgba(242,210,138,.52);background:linear-gradient(90deg,rgba(242,210,138,.16),rgba(79,158,195,.1));border-radius:10px;padding:12px 16px;font-size:21px;line-height:1.45;font-weight:750;color:#ffe4a3}
#footer{position:absolute;left:44px;right:44px;bottom:14px;height:28px;display:flex;align-items:center;justify-content:flex-end;color:#7890a5;font-size:11px;white-space:nowrap;overflow:hidden}
#counter{color:#f2d28a;letter-spacing:.08em}
#unavailable{position:absolute;inset:0;z-index:5;display:flex;align-items:center;justify-content:center;background:#070b12f2;color:#f2d28a;font-size:21px;text-align:center;padding:40px;line-height:1.8}#unavailable[hidden]{display:none}
</style>
<div id="stage">
<header><div><span class="eyebrow">CURRENT AFFAIRS BRIEFING</span><h1>時事ニュースコーナー</h1></div><div id="progress"></div></header>
<main id="slide"><div id="badge"></div><div id="title"></div><div id="topic"></div><ul id="bullets"></ul><div id="highlight"></div></main>
<div id="footer"><span id="counter"></span></div>
</div>
<div id="unavailable" hidden>速報ブリーフィングを読み込めないため休止中</div>
<script>
'use strict';
const FALLBACK_SECONDS=9;
let current=-1,slideCount=0,serverSync=false,lastServerIndex=0,lastGood=null,syncError=false,lastStatusKey='';
function fit(){const el=document.getElementById('stage');const s=Math.min(innerWidth/960,innerHeight/540);el.style.transform=`scale(${s})`;el.style.left=`${(innerWidth-960*s)/2}px`;el.style.top=`${(innerHeight-540*s)/2}px`;}
addEventListener('resize',fit);fit();
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function choose(data){
 const slides=Array.isArray(data.slides)?data.slides:[];
 slideCount=slides.length;
 if(!slideCount)return null;
 serverSync=data.progress&&Number.isInteger(data.progress.active_slide_index);
 if(serverSync){lastServerIndex=data.progress.active_slide_index;return slides[Math.max(0,Math.min(slideCount-1,lastServerIndex))];}
 const fallback=Math.floor(Date.now()/1000/FALLBACK_SECONDS)%slideCount;
 return slides[fallback];
}
function render(data){
 const slide=choose(data);
 if(!slide){document.getElementById('unavailable').hidden=false;return;}
 document.getElementById('unavailable').hidden=true;
 const idx=slide.slide_index|0;
 const statusKey=idx+'/'+slideCount+'/'+(serverSync?'server':'preview')+'/'+(syncError?'retry':'live');
 if(idx===current&&statusKey===lastStatusKey)return;
 current=idx;
 lastStatusKey=statusKey;
 document.getElementById('badge').textContent=slide.badge||'解説';
 document.getElementById('title').textContent=slide.title||'時事ニュースコーナー';
 document.getElementById('topic').textContent=slide.topic||'';
 document.getElementById('bullets').innerHTML=(slide.bullets||[]).map(x=>'<li>'+esc(x)+'</li>').join('');
 document.getElementById('highlight').textContent=slide.highlight||'';
 document.getElementById('counter').textContent=(idx+1)+' / '+slideCount+(serverSync?'':' （プレビュー巡回）')+(syncError?' （同期再試行中）':'');
 document.getElementById('progress').innerHTML=Array.from({length:slideCount},(_,i)=>'<span class="dot'+(i===idx?' on':'')+'"></span>').join('');
}
async function refresh(){
 try{
  const response=await fetch('/api/jiji-news',{cache:'no-store',signal:AbortSignal.timeout(2500)});
  if(!response.ok)throw new Error('bad status');
  const data=await response.json();
  if(!data.ok)throw new Error('bad payload');
  // The payload is fixed for the life of one corner.  A one-shot loopback
  // timeout must not blank the broadcast between narration-synced polls;
  // keep the last verified slide and mark only the small counter as retrying.
  lastGood=data;
  syncError=false;
  render(data);
 }catch(e){
  if(lastGood){
   syncError=true;
   render(lastGood);
  }else{
   document.getElementById('unavailable').hidden=false;
  }
 }
}
refresh();setInterval(refresh,1000);
</script></html>
'''


class JijiNewsViewError(ValueError):
    """Fixed validation failure for the read-only news slide view."""


def load_payload(payload_file) -> dict:
    try:
        raw = Path(payload_file).read_text(encoding="utf-8")
    except OSError:
        raise JijiNewsViewError("payload missing") from None
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise JijiNewsViewError("payload too large")
    try:
        value = json.loads(raw)
    except ValueError:
        raise JijiNewsViewError("payload unreadable") from None
    try:
        return validate_briefing_payload(value)
    except JijiNewsBriefingError as exc:
        raise JijiNewsViewError("payload invalid") from exc


def load_progress(progress_file) -> dict | None:
    if progress_file is None:
        return None
    try:
        raw = Path(progress_file).read_bytes()
        if len(raw) > MAX_PROGRESS_BYTES:
            return None
        value = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    index = value.get("active_slide_index") if isinstance(value, dict) else None
    updated = value.get("updated_at") if isinstance(value, dict) else None
    if (type(index) is not int or isinstance(index, bool) or index < 0
            or type(value.get("speaking")) is not bool
            or type(updated) not in (int, float) or isinstance(updated, bool)
            or not math.isfinite(updated)):
        return None
    return {"active_slide_index": index, "speaking": value["speaking"], "updated_at": updated}


def handler_for(payload: dict, runtime_id: str = "preview", *, generation=None,
                lease_id=None, progress_file=None) -> type:
    payload = validate_briefing_payload(payload)
    if not isinstance(runtime_id, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", runtime_id) is None:
        raise JijiNewsViewError("invalid runtime id")
    if generation is not None and (type(generation) is not int or generation < 1):
        raise JijiNewsViewError("invalid generation")
    if lease_id is not None:
        try:
            if not isinstance(lease_id, str) or str(uuid.UUID(lease_id)) != lease_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise JijiNewsViewError("invalid lease id") from None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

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
            if self.path != "/api/jiji-news":
                self.reply(404, b"not found", "text/plain; charset=utf-8")
                return
            data = dict(payload)
            # ``sources`` is internal verification metadata. The public view must
            # synthesize without exposing publisher names, raw URLs or domains.
            data["slides"] = [
                {key: value for key, value in slide.items() if key != "sources"}
                for slide in data.get("slides", []) if isinstance(slide, dict)
            ]
            data.update(runtime_id=runtime_id, generation=generation, lease_id=lease_id,
                        fallback_slide_seconds=FALLBACK_SLIDE_SECONDS)
            progress = load_progress(progress_file)
            if progress is not None:
                data["progress"] = progress
                data["active_slide_index"] = progress["active_slide_index"]
            self.reply(200, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    return Handler


def serve(payload: dict, *, port: int = DEFAULT_PORT, runtime_id: str = "preview",
          generation=None, lease_id=None, progress_file=None) -> None:
    if type(port) is not int or not 1024 <= port <= 65535:
        raise JijiNewsViewError("invalid port")
    with ThreadingHTTPServer(
        ("127.0.0.1", port),
        handler_for(payload, runtime_id, generation=generation, lease_id=lease_id,
                    progress_file=progress_file),
    ) as server:
        server.serve_forever(poll_interval=0.2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="時事ニュースコーナーの読み取り専用スライド画面")
    parser.add_argument("--payload-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--runtime-id", default="preview")
    parser.add_argument("--generation", type=int)
    parser.add_argument("--lease-id")
    args = parser.parse_args(argv)
    try:
        payload = load_payload(args.payload_file)
        serve(payload, port=args.port, runtime_id=args.runtime_id,
              generation=args.generation, lease_id=args.lease_id,
              progress_file=args.payload_file.parent / PROGRESS_FILENAME)
    except (OSError, JijiNewsViewError, JijiNewsBriefingError):
        print(json.dumps({"ok": False, "reason": "view-unavailable"}))
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
