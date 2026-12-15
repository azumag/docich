"""Read-only, loopback-only presentation for ``new_corner_runtime`` corners.

One generic view serves every corner registered in ``CORNER_SPECS``; the
payload file written by the program adapter selects which corner is on air.
The view never computes content on its own: it re-derives overlay, frames and
the status entry through the deterministic runtime contract in
:mod:`docich.new_corner_runtime` on every load, so a missing, tampered or
contract-breaking payload keeps this process from serving (fail-closed, no
stale board). The page carries a persistent marker distinguishing a synthetic
fixture payload from a verified-material production record.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import uuid

from .new_corner_runtime import (
    CORNER_SPECS,
    CornerRuntimeError,
    citation_urls,
    progress_frames,
    render_overlay,
    spec_for,
    status_overlay_entry,
    validate_map_spec,
    validate_status,
)

#: One loopback port per registered corner view. New corners take the next
#: free port explicitly; the mapping is part of the reviewed broadcast surface.
PORTS = {
    "geography-world": 8811,
    "international-politics": 8812,
    "engineering": 8814,
    "english": 8815,
    "physics": 8816,
    "architecture": 8817,
    "electronics": 8818,
    "information_engineering": 8819,
    "mega-infrastructure": 8820,
    "world-history": 8821,
    "research-paper": 8822,
    "ai-civilization-observer": 8823,
}
DEFAULT_PORT = 8811
PAGE_SECONDS = 12
MAX_RUNTIME_ID_CHARS = 128
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_BASEMAP_BYTES = 128 * 1024
BASEMAP_PATH = Path(__file__).resolve().parent / "assets" / "ne_110m_land_simplified.json"
MAX_BASEMAP_POINTS = 12000
ACTIVE_FRAME_FILENAME = "active_frame.json"
MAX_ACTIVE_FRAME_BYTES = 4096


def view_name_for(corner_id: str) -> str:
    if corner_id not in CORNER_SPECS:
        raise CornerRuntimeError(f"unknown corner runtime spec: {corner_id}")
    return f"{corner_id}-view"


def port_for(corner_id: str) -> int:
    port = PORTS.get(corner_id)
    if port is None:
        raise CornerRuntimeError(f"no broadcast view port registered for {corner_id}")
    return port


HTML = r'''<!doctype html>
<html lang="ja" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>docich corner</title>
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#0a0d12;color:#f2f5f8;font-family:"Noto Sans CJK JP","Yu Gothic",sans-serif}
#stage{position:absolute;width:960px;height:540px;transform-origin:top left;padding:14px 24px 14px;background:radial-gradient(ellipse at 25% 15%,#16222e 0,#10161f 55%,#0a0d12 100%);overflow:hidden}
header{height:56px;display:flex;align-items:flex-end;justify-content:space-between;border-bottom:1px solid #2c4256;padding-bottom:6px}
h1{font-size:24px;line-height:1.1;letter-spacing:.03em;margin:0;font-weight:800;color:#cfe3f4}.eyebrow{font-size:8px;letter-spacing:.3em;color:#7fa8c9;display:block;margin-bottom:2px}
.sub{font-size:11px;color:#9db4c6;margin-top:2px;max-width:640px;white-space:nowrap;overflow:hidden}
.tags{display:flex;gap:6px;align-items:center;flex:none}
.tag{border:1px solid #3a5a72;background:#14202c;color:#a9cbe4;padding:4px 8px;border-radius:99px;font-size:10px;letter-spacing:.05em;white-space:nowrap}
.tag.src{color:#f4d9a0;border-color:#8a6b3a}
#status-line{height:24px;display:flex;align-items:center;justify-content:space-between;color:#9db4c6;font-size:11px;white-space:nowrap;overflow:hidden}
.dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:#7fc9d4;margin-right:6px}
#content{height:calc(100% - 128px);display:block}
#stage.map-mode #content{display:grid;grid-template-columns:52% 48%;gap:10px}
#board{height:100%;border:1px solid #243747;border-radius:10px;background:linear-gradient(150deg,#12202b99,#0d141ecc);padding:14px 20px 10px;overflow:hidden}
#map-panel{display:none;height:100%;min-width:0;border:1px solid #243747;border-radius:10px;background:#0c1720;padding:8px;flex-direction:column;overflow:hidden}
#stage.map-mode #map-panel{display:flex}
#map-canvas{width:100%;height:330px;border-radius:6px;background:#07111a;flex:none}
#map-legend{display:flex;gap:8px;flex-wrap:wrap;margin-top:6px;color:#9db4c6;font-size:9px;line-height:14px}
.legend-item{display:flex;align-items:center;gap:3px;white-space:nowrap}.swatch{width:8px;height:8px;border-radius:50%;display:inline-block}.swatch.line{border-radius:0;height:2px;width:14px}.swatch.zone{background:transparent;border:1px solid currentColor}
#map-attribution{margin-top:auto;color:#60798e;font-size:8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#label-tag{display:inline-block;border:1px solid #3a5a72;background:#14202c;color:#a9cbe4;padding:2px 10px;border-radius:99px;font-size:11px;font-weight:700;letter-spacing:.08em;margin-bottom:6px}
#label-tag.fact{color:#8fd4a8;border-color:#3a6b4a}
#label-tag.analysis{color:#e8c96a;border-color:#6b5a2a}
#label-tag.forecast{color:#c99fe8;border-color:#5a3a6b}
#label-tag.caveat{color:#e8a88f;border-color:#6b4a3a}
#heading{font-size:21px;font-weight:800;line-height:1.25;color:#eaf3fb;margin-bottom:8px}
#text{font-size:15px;line-height:1.65;color:#d5e4f0;white-space:pre-line}
#stage.map-mode #heading{font-size:18px}#stage.map-mode #text{font-size:12px;line-height:1.55}
#footer{position:absolute;left:24px;right:24px;bottom:6px;display:flex;justify-content:space-between;color:#6f8aa0;font-size:9px;line-height:12px;white-space:nowrap;overflow:hidden}
#page-dots{display:flex;gap:6px;align-items:center}.page-dot{width:7px;height:7px;border-radius:50%;background:#243747}.page-dot.on{background:#7fa8c9}
#unavailable{position:absolute;inset:0;z-index:5;display:flex;align-items:center;justify-content:center;background:#0a0d12ee;color:#cfe3f4;text-align:center;font-size:20px;line-height:1.7;padding:40px}
#unavailable[hidden]{display:none}
</style>
<div id="stage">
<header>
<div><span class="eyebrow" id="eyebrow">DOCICH CORNER</span><h1 id="title"></h1><div class="sub" id="question"></div></div>
<div class="tags"><span class="tag" id="segment-tag" hidden></span><span class="tag src" id="source-tag"></span></div>
</header>
<div id="status-line"><span><i class="dot"></i><span id="frame-kind">読み込み中</span></span><span id="citations"></span></div>
<div id="content">
<section id="map-panel" aria-label="offline thematic map">
<canvas id="map-canvas" width="470" height="330"></canvas>
<div id="map-legend"></div>
<div id="map-attribution"></div>
</section>
<section id="board">
<span id="label-tag" hidden></span>
<div id="heading"></div>
<div id="text"></div>
</section>
</div>
<div id="page-dots"></div>
<div id="footer"><span id="caveat"></span><span id="counter"></span></div>
</div>
<div id="unavailable" hidden>コーナー内容を読み込めないため休止中</div>
<script>
'use strict';
function fit(){const el=document.getElementById('stage');const s=Math.max(innerWidth/960,innerHeight/540);el.style.transform=`scale(${s})`;el.style.left=`${(innerWidth-960*s)/2}px`;el.style.top=`${(innerHeight-540*s)/2}px`;}
addEventListener('resize',fit);fit();
const KIND={start:'開始',section:'セクション',end:'終了'};
function showUnavailable(on){document.getElementById('unavailable').hidden=!on;}
function lines(v){return Array.isArray(v)?v.map(s=>'・'+s).join('\n'):String(v||'');}
function step(span){for(const v of [1,2,5,10,15,30,45]){if(span/v<=8)return v;}return 90;}
function focusSets(key){
 const all=key==='start'||key==='end'||key==='mapFocus';
 const out={m:new Set(),r:new Set(),z:new Set(),all};
 if(all)return out;
 if(key==='terrainClimate'){out.z=new Set(['mountain','climate']);}
 else if(key==='population'){out.m=new Set(['city','port']);}
 else if(key==='resources'){out.m=new Set(['resource']);out.z=new Set(['resource']);}
 else if(key==='transportRoutes'){out.r=new Set(['sea','land','canal','river','corridor']);out.m=new Set(['port','chokepoint','city']);}
 else if(key==='industry'){out.m=new Set(['port','resource','city']);out.z=new Set(['resource']);}
 else if(key==='historyPoliticsImpact'||key==='currentMeaning'){out.m=new Set(['chokepoint','port','landmark']);out.r=new Set(['sea','canal','corridor']);out.z=new Set(['border']);}
 return out;
}
function active(kind,kindSet,all){return all||kindSet.has(kind);}
function drawMap(spec,frame){
 const canvas=document.getElementById('map-canvas'),ctx=canvas.getContext('2d');
 if(!ctx||!baseMap)return;
 const w=canvas.width,h=canvas.height,b=spec.bbox,minLon=b[0],minLat=b[1],maxLon=b[2],maxLat=b[3];
 const sx=w/(maxLon-minLon),sy=h/(maxLat-minLat);
 const xy=(lat,lon)=>[(lon-minLon)*sx,(maxLat-lat)*sy];
 ctx.clearRect(0,0,w,h);ctx.fillStyle='#07111a';ctx.fillRect(0,0,w,h);
 ctx.lineWidth=1;ctx.strokeStyle='#244357';ctx.fillStyle='#182f3f';
 const clipEdge=(pts,inside,intersect)=>{
  const out=[];
  for(let i=0;i<pts.length;i++){
   const cur=pts[i],prev=pts[(i+pts.length-1)%pts.length],ci=inside(cur),pi=inside(prev);
   if(ci){if(!pi)out.push(intersect(prev,cur));out.push(cur);}
   else if(pi)out.push(intersect(prev,cur));
  }
  return out;
 };
 const xAt=(a,b,y)=>[a[0]+(b[0]-a[0])*(y-a[1])/((b[1]-a[1])||1e-9),y];
 const yAt=(a,b,x)=>[x,a[1]+(b[1]-a[1])*(x-a[0])/((b[0]-a[0])||1e-9)];
 const clipRing=ring=>{
  let pts=ring.map(pt=>[pt[0],pt[1]]);
  pts=clipEdge(pts,p=>p[0]>=minLon,(a,b)=>yAt(a,b,minLon));
  pts=clipEdge(pts,p=>p[0]<=maxLon,(a,b)=>yAt(a,b,maxLon));
  pts=clipEdge(pts,p=>p[1]>=minLat,(a,b)=>xAt(a,b,minLat));
  pts=clipEdge(pts,p=>p[1]<=maxLat,(a,b)=>xAt(a,b,maxLat));
  return pts;
 };
 for(const poly of baseMap.polygons||[]){
  const ring=poly&&poly[0];if(!Array.isArray(ring)||ring.length<3)continue;
  const clipped=clipRing(ring);if(clipped.length<3)continue;
  ctx.beginPath();
  clipped.forEach((pt,i)=>{const p=xy(pt[1],pt[0]);if(i)ctx.lineTo(p[0],p[1]);else ctx.moveTo(p[0],p[1]);});
  ctx.closePath();ctx.fill();ctx.stroke();
 }
 ctx.strokeStyle='#24435766';ctx.lineWidth=0.7;ctx.beginPath();
 const ls=step(maxLon-minLon),ts=step(maxLat-minLat);
 for(let lon=Math.ceil(minLon/ls)*ls;lon<maxLon;lon+=ls){const x=(lon-minLon)*sx;ctx.moveTo(x,0);ctx.lineTo(x,h);}
 for(let lat=Math.ceil(minLat/ts)*ts;lat<maxLat;lat+=ts){const y=(maxLat-lat)*sy;ctx.moveTo(0,y);ctx.lineTo(w,y);}
 ctx.stroke();
 const focus=focusSets(frame.key);
 ctx.lineWidth=1.4;
 for(const z of spec.zones||[]){
  const p=xy(z.lat,z.lon),on=active(z.kind,focus.z,focus.all),r=Math.max(5,(z.radiusKm/111)*sy);
  ctx.globalAlpha=on?0.9:0.22;ctx.strokeStyle={mountain:'#b99fe8',climate:'#6fcbd4',resource:'#e8c96a',border:'#e88f9f'}[z.kind]||'#9db4c6';
  ctx.beginPath();ctx.arc(p[0],p[1],r,0,Math.PI*2);ctx.stroke();
  if(on){ctx.fillStyle=ctx.strokeStyle;ctx.font='9px sans-serif';ctx.fillText(z.label,p[0]+r+3,p[1]+3);}
 }
 for(const route of spec.routes||[]){
  const on=active(route.kind,focus.r,focus.all);ctx.globalAlpha=on?1:0.25;ctx.lineWidth=on?3:1.5;
  ctx.strokeStyle={sea:'#62b7e8',land:'#9fd48f',canal:'#f0d66f',river:'#6fcbd4',corridor:'#e89fd4'}[route.kind]||'#a9cbe4';
  ctx.beginPath();(route.points||[]).forEach((pt,i)=>{const p=xy(pt[0],pt[1]);if(i)ctx.lineTo(p[0],p[1]);else ctx.moveTo(p[0],p[1]);});ctx.stroke();
  if(on&&route.points&&route.points.length){const mid=route.points[Math.floor(route.points.length/2)],p=xy(mid[0],mid[1]);ctx.fillStyle=ctx.strokeStyle;ctx.font='9px sans-serif';ctx.fillText(route.label,p[0]+4,p[1]-4);}
 }
 for(const marker of spec.markers||[]){
  const p=xy(marker.lat,marker.lon),on=active(marker.kind,focus.m,focus.all);
  const color={city:'#d8ecff',port:'#62b7e8',chokepoint:'#ff9e7a',resource:'#e8c96a',landmark:'#b99fe8'}[marker.kind]||'#d8ecff';
  ctx.globalAlpha=on?1:0.28;ctx.fillStyle=color;ctx.strokeStyle='#07111a';ctx.lineWidth=1;
  ctx.beginPath();
  if(marker.kind==='chokepoint'){ctx.moveTo(p[0],p[1]-5);ctx.lineTo(p[0]+5,p[1]);ctx.lineTo(p[0],p[1]+5);ctx.lineTo(p[0]-5,p[1]);ctx.closePath();}
  else ctx.arc(p[0],p[1],on?4:2.8,0,Math.PI*2);
  ctx.fill();ctx.stroke();
  if(on){ctx.font='9px sans-serif';ctx.fillText(marker.label,p[0]+6,p[1]+3);}
 }
 const cp=xy(spec.center[0],spec.center[1]);ctx.globalAlpha=0.85;ctx.strokeStyle='#f2f5f8';ctx.lineWidth=1;
 ctx.beginPath();ctx.moveTo(cp[0]-5,cp[1]);ctx.lineTo(cp[0]+5,cp[1]);ctx.moveTo(cp[0],cp[1]-5);ctx.lineTo(cp[0],cp[1]+5);ctx.stroke();
 ctx.globalAlpha=1;
 const legend=document.getElementById('map-legend');legend.replaceChildren();
 [['地点','#d8ecff','dot'],['港・要衝','#62b7e8','dot'],['資源','#e8c96a','dot'],['航路','#62b7e8','line'],['領域','#6fcbd4','zone']].forEach(row=>{
  const item=document.createElement('span');item.className='legend-item';const sw=document.createElement('i');sw.className='swatch '+row[2];sw.style.background=row[2]==='zone'?'transparent':row[1];sw.style.color=row[1];sw.style.borderColor=row[1];item.append(sw,document.createTextNode(row[0]));legend.append(item);
 });
 document.getElementById('map-attribution').textContent=(baseMap.attribution||'Natural Earth')+' / 概略図・航海測量用ではありません';
}
function activeIndex(payload){
 const frame=payload&&payload.activeFrame;
 if(!frame||!Number.isInteger(frame.index)||frame.index<0||frame.index>=payload.frames.length)return null;
 return frame.index;
}
function render(data,index){
 const frame=data.frames[index];
 document.getElementById('frame-kind').textContent=(KIND[frame.kind]||frame.kind)+`（${index+1}/${data.frames.length}）`;
 const tag=document.getElementById('label-tag');
 if(frame.kind==='section'&&frame.label){tag.hidden=false;tag.textContent=frame.label;tag.className=frame.label;}
 else if(frame.kind==='end'){tag.hidden=false;tag.textContent='caveat';tag.className='caveat';}
 else{tag.hidden=true;}
 document.getElementById('heading').textContent=frame.heading||'';
 const textEl=document.getElementById('text');
 textEl.textContent=lines(frame.text);
 const isMap=frame.key==='worldMap'||frame.key==='haloWorldMap';
 textEl.style.fontFamily=isMap?'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace':'';
 textEl.style.fontSize=isMap?'11px':'';
 textEl.style.lineHeight=isMap?'1.2':'';
 const useMap=data.mapSpec&&baseMap;
 document.getElementById('stage').classList.toggle('map-mode',!!useMap);
 if(useMap)drawMap(data.mapSpec,frame);
 const dots=document.getElementById('page-dots');dots.replaceChildren();
 for(let i=0;i<data.frames.length;i++){const d=document.createElement('i');d.className='page-dot'+(i===index?' on':'');dots.append(d);}
 document.getElementById('counter').textContent=`${index+1} / ${data.frames.length}`;
 showUnavailable(false);
}
let data=null;let baseMap=null;let page=0;let timer=null;let activeOwned=false;let polling=false;
async function load(){
 try{
  const response=await fetch('/api/new-corner',{cache:'no-store',signal:AbortSignal.timeout(2500)});
  if(!response.ok)throw new Error('unavailable');
  const payload=await response.json();
  if(payload.ok!==true||!Array.isArray(payload.frames)||payload.frames.length<3)throw new Error('invalid');
  if(payload.mapSpec){
   const mapResponse=await fetch('/api/new-corner-basemap',{cache:'no-store',signal:AbortSignal.timeout(2500)});
   if(!mapResponse.ok)throw new Error('basemap unavailable');
   baseMap=await mapResponse.json();
   if(!Array.isArray(baseMap.polygons))throw new Error('basemap invalid');
  }
  data=payload;
  const synced=activeIndex(data);
  if(synced!==null){activeOwned=true;page=synced;}
  document.getElementById('eyebrow').textContent=(data.corner||'').toUpperCase();
  document.getElementById('title').textContent=data.title;
  document.getElementById('question').textContent=data.question||'';
  document.getElementById('source-tag').textContent=data.isSynthetic===true?'合成fixture（非本番）':'実材料ベース・出典URL保持';
  const seg=document.getElementById('segment-tag');
  if(Array.isArray(data.segmentLabels)&&data.segmentLabels.length){seg.textContent='labels: '+data.segmentLabels.join('/');seg.hidden=false;}
  document.getElementById('citations').textContent=`出典 ${data.citationUrls.length} 件を保持`;
  document.getElementById('caveat').textContent=data.caveatFooter||'';
  showUnavailable(false);render(data,page);
 }catch(_){showUnavailable(true);document.getElementById('frame-kind').textContent='内容を再確認中';}
}
async function pollActive(){
 if(!data||polling)return;polling=true;
 try{
  const response=await fetch('/api/new-corner',{cache:'no-store',signal:AbortSignal.timeout(1500)});
  if(!response.ok)throw new Error('unavailable');
  const payload=await response.json();
  const synced=activeIndex(payload);
  if(synced!==null){
   activeOwned=true;
   if(synced!==page){page=synced;render(data,page);}
  }else activeOwned=false;
 }catch(_){/* keep the last good frame during one transient read failure */}
 finally{polling=false;}
}
function schedule(){
 if(timer)clearInterval(timer);
 timer=setInterval(()=>{if(!data||activeOwned)return;page=(page+1)%data.frames.length;render(data,page);},__PAGE_SECONDS__*1000);
 setInterval(pollActive,1000);pollActive();
}
load().then(schedule);
</script></html>'''.replace("__PAGE_SECONDS__", str(PAGE_SECONDS))


class NewCornerViewError(ValueError):
    """The view request or the stored payload violates a fixed bound."""


def load_world_basemap(path=None) -> dict:
    """Load and bound-check the bundled offline Natural Earth land outline."""

    path = Path(path or BASEMAP_PATH)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        raise NewCornerViewError("world basemap missing") from None
    if len(raw.encode("utf-8")) > MAX_BASEMAP_BYTES:
        raise NewCornerViewError("world basemap too large")
    try:
        data = json.loads(raw, parse_constant=lambda _v: (_ for _ in ()).throw(ValueError("nonfinite")))
    except ValueError:
        raise NewCornerViewError("world basemap unreadable") from None
    if (not isinstance(data, dict)
            or data.get("schema") != "docich-world-basemap/v1"
            or not isinstance(data.get("attribution"), str)
            or not isinstance(data.get("polygons"), list)):
        raise NewCornerViewError("world basemap invalid")
    point_count = 0
    for polygon in data["polygons"]:
        if not isinstance(polygon, list) or not polygon:
            raise NewCornerViewError("world basemap invalid")
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4:
                raise NewCornerViewError("world basemap invalid")
            point_count += len(ring)
            if point_count > MAX_BASEMAP_POINTS:
                raise NewCornerViewError("world basemap too detailed")
            for point in ring:
                if (not isinstance(point, list) or len(point) != 2
                        or type(point[0]) not in (int, float)
                        or type(point[1]) not in (int, float)
                        or not math.isfinite(point[0]) or not math.isfinite(point[1])
                        or not -180 <= point[0] <= 180 or not -90 <= point[1] <= 90):
                    raise NewCornerViewError("world basemap invalid")
    return data


def load_payload(payload_file) -> dict:
    """Read the adapter-written record and re-derive everything (fail-closed).

    The payload file is transient runtime state: regenerated on every start
    and removed with the runtime directory. The stored record is validated
    through the same runtime contract the production runner applied, so a
    tampered file fails instead of reaching the broadcast frame.
    """
    try:
        raw = Path(payload_file).read_text(encoding="utf-8")
    except OSError:
        raise NewCornerViewError("new-corner payload missing") from None
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise NewCornerViewError("new-corner payload too large")
    try:
        stored = json.loads(raw)
    except ValueError:
        raise NewCornerViewError("new-corner payload unreadable") from None
    if not isinstance(stored, dict) or stored.get("corner") not in CORNER_SPECS:
        raise NewCornerViewError("new-corner payload invalid")
    record = stored.get("record")
    if not isinstance(record, dict) or record.get("corner") != stored["corner"]:
        raise NewCornerViewError("new-corner record invalid")
    corner_id = stored["corner"]
    try:
        overlay = render_overlay(record, corner_id)
        frames = progress_frames(record, corner_id)
        entry = validate_status(record, frames, corner_id)
        status_overlay_entry(record, corner_id)
        urls = citation_urls(record, corner_id)
    except (CornerRuntimeError, TypeError, ValueError, KeyError) as exc:
        raise NewCornerViewError("new-corner record failed the runtime contract") from exc
    synthetic = record.get("isSyntheticFixture") is True
    caveat_values = overlay.get("caveats") or {}
    spec = spec_for(corner_id)
    container = record.get(spec.container)
    map_spec = None
    if corner_id == "geography-world" and isinstance(container, dict):
        map_spec = validate_map_spec(container.get("mapSpec"))
    return {
        "ok": True,
        "corner": corner_id,
        "view": view_name_for(corner_id),
        "title": overlay["title"],
        "question": overlay.get("question"),
        "summary": overlay.get("summary"),
        "isSynthetic": synthetic,
        "mapSpec": map_spec,
        "segmentLabels": list(overlay.get("segmentLabels") or []),
        "citationUrls": list(urls),
        "frames": [
            {
                "index": frame["index"],
                "kind": frame["kind"],
                "label": frame.get("label"),
                "key": frame.get("key"),
                "heading": frame.get("heading"),
                "text": frame.get("text"),
            }
            for frame in frames
        ],
        "statusEntry": entry,
        "caveatFooter": " / ".join(str(v) for v in caveat_values.values())[:300],
        "pageSeconds": PAGE_SECONDS,
    }




def read_active_frame(path, frame_count: int) -> dict | None:
    """Read the manager-published frame pointer without failing the board."""

    if path is None or type(frame_count) is not int or frame_count < 1:
        return None
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    if len(raw.encode("utf-8")) > MAX_ACTIVE_FRAME_BYTES:
        return None
    try:
        data = json.loads(raw, parse_constant=lambda _v: (_ for _ in ()).throw(ValueError("nonfinite")))
    except ValueError:
        return None
    index = data.get("active_frame_index") if isinstance(data, dict) else None
    if (type(index) is not int or isinstance(index, bool)
            or not 0 <= index < frame_count):
        return None
    return {
        "index": index,
        "speaking": data.get("speaking") is True,
        "updatedAt": data.get("updated_at") if type(data.get("updated_at")) in (int, float) else None,
    }


def handler_for(payload: dict, runtime_id: str = "preview", *, generation=None,
                lease_id=None, base_map=None, active_frame_file=None) -> type:
    if not isinstance(runtime_id, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", runtime_id) is None:
        raise NewCornerViewError("invalid runtime id")
    if generation is not None and (type(generation) is not int or generation < 1):
        raise NewCornerViewError("invalid generation")
    if lease_id is not None:
        try:
            if not isinstance(lease_id, str) or str(uuid.UUID(lease_id)) != lease_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise NewCornerViewError("invalid lease id") from None
    if base_map is None and payload.get("corner") == "geography-world":
        base_map = load_world_basemap()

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
            if self.path == "/api/new-corner-basemap":
                if base_map is None:
                    self.reply(404, b"not found", "text/plain; charset=utf-8")
                    return
                self.reply(200, json.dumps(base_map, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                           "application/json; charset=utf-8")
                return
            if self.path != "/api/new-corner":
                self.reply(404, b"not found", "text/plain; charset=utf-8")
                return
            data = dict(payload)
            data.update(runtime_id=runtime_id, generation=generation, lease_id=lease_id)
            active = read_active_frame(active_frame_file, len(data.get("frames") or ()))
            if active is not None:
                data["activeFrame"] = active
            self.reply(200, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    return Handler


def serve(payload: dict, *, port: int = DEFAULT_PORT, runtime_id: str = "preview",
          generation=None, lease_id=None, active_frame_file=None) -> None:
    if type(port) is not int or not 1024 <= port <= 65535:
        raise NewCornerViewError("invalid port")
    # No --host switch: the listener can never bind publicly by configuration.
    with ThreadingHTTPServer(
        ("127.0.0.1", port),
        handler_for(payload, runtime_id, generation=generation, lease_id=lease_id,
                    active_frame_file=active_frame_file),
    ) as server:
        server.serve_forever(poll_interval=0.2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="new_corner_runtime コーナーの読み取り専用画面")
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
              active_frame_file=Path(args.payload_file).with_name(ACTIVE_FRAME_FILENAME))
    except (OSError, NewCornerViewError, CornerRuntimeError):
        # Fixed, non-sensitive line only.
        print(json.dumps({"ok": False, "reason": "view-unavailable"}))
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
