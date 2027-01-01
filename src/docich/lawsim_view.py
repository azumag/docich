"""Read-only, loopback-only 共産主義法律シミュレーター presentation (#697).

The view is the display half of the law-simulator corner. It renders one
already-computed session payload to rotating pages and never computes state on
its own: the program adapter writes the payload before the switch commits and
a missing or invalid payload keeps this process from serving at all
(fail-closed, no stale board).

The payload stores only the authored *session*; the view re-derives the whole
trace through the deterministic engine in
:mod:`docich.communist_law_simulator` on every load. A tampered or truncated
file therefore cannot reach the broadcast frame: the same fail-closed
re-validation contract the doushi view applies to its ranking.

Every displayed name, law, metric and event is fictional synthetic content and
the page keeps the 合成シミュレーション marker visible at all times.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import uuid

from .communist_law_simulator import (
    CORNER_ID,
    LAWS,
    METRIC_LABELS,
    WARNING_THRESHOLDS,
    LawSimError,
    parse_session,
    progress_frames,
    render_overlay,
    validate_status,
)
from .lawsim_story import frame_story

DEFAULT_PORT = 8808
VIEW_NAME = "lawsim-view"
#: design: 1 frame 16 秒。最長バンク（1 start + 11 turns + 1 end）で
#: 208 秒 ≈ 既定 duration 4 分に収まる。
PAGE_SECONDS = 16
PROGRESS_FILENAME = "lawsim_progress.json"
MAX_RUNTIME_ID_CHARS = 128
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_PROGRESS_BYTES = 4096

HTML = r'''<!doctype html>
<html lang="ja" translate="no"><meta charset="utf-8"><meta name="google" content="notranslate"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>共産主義法律シミュレーター</title>
<style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#0a0d12;color:#f2f5f8;font-family:"Noto Sans CJK JP","Yu Gothic",sans-serif}
#stage{position:absolute;width:960px;height:540px;transform-origin:top left;background:radial-gradient(ellipse at 25% 15%,#2a1c1c 0,#151019 55%,#0a0d12 100%);overflow:hidden}
header{height:46px;display:flex;align-items:flex-end;justify-content:space-between;padding:6px 14px 4px;border-bottom:1px solid #4a3040}
h1{font-size:19px;line-height:1.1;letter-spacing:.04em;margin:0;font-weight:800;color:#f4d9a0}.eyebrow{font-size:8px;letter-spacing:.3em;color:#c98f8f;display:block;margin-bottom:1px}
.sub{font-size:11px;color:#c4b3a4;margin-top:1px}.tags{display:flex;gap:6px;align-items:center}
.tag{border:1px solid #6b4a3a;background:#241823;color:#e8b7a0;padding:4px 8px;border-radius:99px;font-size:10px;letter-spacing:.05em;white-space:nowrap}
.tag.goal{color:#f4d9a0;border-color:#8a6b3a}
#status-line{height:20px;display:flex;align-items:center;justify-content:space-between;padding:0 14px;color:#b7a99b;font-size:11px;white-space:nowrap;overflow:hidden}
.dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:#e8b7a0;margin-right:6px}
#main{position:absolute;left:12px;right:12px;top:68px;bottom:30px;display:flex;gap:10px}
#city{position:relative;flex:0 0 610px;height:100%;border:1px solid #3d2c38;border-radius:10px;overflow:hidden;background:#0d1420}
canvas#scene{position:absolute;inset:0;width:100%;height:100%}
#rules{position:absolute;left:50%;top:42%;transform:translate(-50%,-50%);width:400px;border:1px solid #4a3040;border-radius:10px;background:#170f1ae8;padding:10px 14px;z-index:2}
#rules[hidden]{display:none}
.rules-title{font-size:12px;line-height:1.3;color:#f4d9a0;font-weight:700;letter-spacing:.1em;margin-bottom:4px}
.rules-line{font-size:12.5px;line-height:1.55;color:#e6d8c8}
#telop{position:absolute;left:8px;right:8px;bottom:6px;z-index:2;background:rgba(10,13,18,0.78);border:1px solid #3d2c38;border-radius:6px;color:#f0e2c8;font-size:11.5px;line-height:1.45;padding:4px 9px;white-space:normal;overflow:hidden;overflow-wrap:anywhere}
#board{flex:1;min-width:0;height:100%;border:1px solid #3d2c38;border-radius:10px;background:linear-gradient(150deg,#1d141d99,#120d16cc);padding:7px 12px 6px;overflow:hidden;display:flex;flex-direction:column}
#lawline{display:flex;align-items:center;gap:8px;font-weight:700;color:#f4d9a0;font-size:13px;line-height:1.3;white-space:nowrap;overflow:hidden;margin-bottom:4px;flex:none}
#cat{border:1px solid #5a4a3a;background:#1d1420;color:#e8c96a;padding:1px 8px;border-radius:99px;font-size:10px;font-weight:600;white-space:nowrap}
#lawinfo{display:flex;gap:8px;align-items:stretch;margin-bottom:4px;min-height:0;flex:none}
#lawinfo[hidden]{display:none}
.law-main{flex:1;min-width:0}
#law-summary{font-size:12px;line-height:1.4;color:#e6d8c8}
#law-risks{font-size:10.5px;line-height:1.35;color:#c98f8f;margin-top:1px}
.vote{width:104px;flex:none;border:1px solid #4a3040;border-radius:8px;padding:4px 6px;text-align:center;background:#170f1a}
.vote-num{font-size:20px;font-weight:800;color:#f4d9a0;line-height:1.1}
.vote-label{font-size:9px;line-height:1.3;color:#b7a99b;letter-spacing:.06em}
.vote-track{height:5px;border-radius:3px;background:#1a1420;margin-top:3px;overflow:hidden}
.vote-fill{height:100%;border-radius:3px;background:#f4d9a0}
#reaction{font-size:10.5px;line-height:1.3;color:#d8b8a8;margin-top:2px;font-style:italic}
#verdict{border-radius:8px;padding:6px 10px;margin-bottom:4px;border:1px solid #4a3040;background:#170f1a;flex:none}
#verdict[hidden]{display:none}
#verdict.win{border-color:#8a6b3a;background:#241c10}
#verdict.lose{border-color:#8a3a3a;background:#241010}
.verdict-main{font-size:15px;font-weight:800;line-height:1.3}
.verdict-sub{font-size:10.5px;line-height:1.3;color:#c9b8a5;margin-top:1px}
#deltas{font-size:11.5px;line-height:1.4;color:#e6d8c8;white-space:pre-line;margin:0 0 3px;flex:none;min-height:14px}
#bars{flex:1;min-height:0;overflow:hidden}
.bar-row{display:flex;align-items:center;gap:6px;margin:2.5px 0}
.bar-label{width:58px;font-size:10.5px;line-height:1.3;color:#b7a99b;text-align:right;white-space:nowrap;flex:none}
.bar-track{flex:1;height:12px;border-radius:6px;background:#1a1420;border:1px solid #322533;overflow:hidden}
.bar-fill{height:100%;border-radius:5px}
.bar-value{width:26px;font-size:11.5px;line-height:1.2;font-weight:750;text-align:right;flex:none}
.bar-delta{width:34px;font-size:10px;line-height:1.3;font-weight:700;text-align:left;white-space:nowrap;flex:none}
.bar-delta.up{color:#7fd48a}
.bar-delta.down{color:#e87f7f}
.bar-row.danger .bar-value{color:#e87f7f}
.bar-row.danger .bar-track{border-color:#8a3a3a}
#events{margin-top:2px;font-size:11px;line-height:1.4;color:#f0c7a8;white-space:pre-line;flex:none}
#events .warn{display:block;border-left:3px solid #e87f7f;padding-left:7px;margin:1px 0}
#agenda{margin-top:2px;font-size:10.5px;line-height:1.3;color:#9fbfaf;flex:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#statusline2{margin-top:1px;font-size:10.5px;line-height:1.3;color:#c9b8a5;flex:none;min-height:13px}
#page-dots{display:flex;gap:5px;align-items:center;flex:none;margin-top:2px}
.page-dot{width:6px;height:6px;border-radius:50%;background:#3d2c38}.page-dot.on{background:#c98f8f}
#footer{position:absolute;left:14px;right:14px;bottom:4px;display:flex;justify-content:space-between;color:#8a7468;font-size:9px;line-height:12px;white-space:nowrap;overflow:hidden}
#unavailable{position:absolute;inset:0;z-index:5;display:flex;align-items:center;justify-content:center;background:#0a0d12ee;color:#f0d9ad;text-align:center;font-size:20px;line-height:1.7;padding:40px}
#unavailable[hidden]{display:none}
</style>
<div id="stage">
<header>
<div><span class="eyebrow">COMMUNIST LAW SIMULATOR</span><h1 id="title">共産主義法律シミュレーター</h1><div class="sub" id="republic"></div></div>
<div class="tags"><span class="tag goal" id="goal-tag" hidden></span><span class="tag">合成シミュレーション・非本番</span></div>
</header>
<div id="status-line"><span><i class="dot"></i><span id="frame-kind">開会を準備中</span></span><span id="status-text"></span></div>
<div id="main">
<div id="city"><canvas id="scene"></canvas>
<div id="rules" hidden><div class="rules-title">この会期のルール</div><div class="rules-line" id="rules-goal"></div><div class="rules-line" id="rules-collapse"></div><div class="rules-line" id="rules-premise"></div></div>
<div id="telop"></div>
</div>
<section id="board">
<div id="lawline"><span id="cat" hidden></span><span id="lawline-text"></span></div>
<div id="verdict" hidden><div class="verdict-main" id="verdict-main"></div><div class="verdict-sub" id="verdict-sub"></div></div>
<div id="lawinfo" hidden><div class="law-main"><div id="law-summary"></div><div id="law-risks"></div><div id="reaction"></div></div><div class="vote"><div class="vote-num" id="vote-num"></div><div class="vote-label">場内採決 賛成（合成）</div><div class="vote-track"><div class="vote-fill" id="vote-fill"></div></div></div></div>
<div id="deltas"></div>
<div id="bars"></div>
<div id="events"></div>
<div id="agenda"></div>
<div id="statusline2"></div>
<div id="page-dots"></div>
</section>
</div>
<div id="footer"><span id="caveat"></span><span id="counter"></span></div>
</div>
<div id="unavailable" hidden>会議記録を読み込めないため休止中</div>
<script>
'use strict';
const COLORS={production:'#7fd48a',support:'#7fc9d4',discipline:'#e8c96a',reserves:'#8fa8e8',blackMarket:'#e87f7f',planProgress:'#c99fe8'};
const METRIC_KEYS=['production','support','discipline','reserves','blackMarket','planProgress'];
const DANGER={support:v=>v<=25,reserves:v=>v<=10,blackMarket:v=>v>=50,discipline:v=>v<=30};
function fit(){const el=document.getElementById('stage');const s=Math.max(innerWidth/960,innerHeight/540);el.style.transform=`scale(${s})`;el.style.left=`${(innerWidth-960*s)/2}px`;el.style.top=`${(innerHeight-540*s)/2}px`;}
addEventListener('resize',fit);fit();

/* ---- isometric planned-city renderer (single Canvas2D, ~10fps) ---- */
const SCENE=document.getElementById('scene');
const CX=SCENE.getContext('2d');
SCENE.width=610;SCENE.height=442;
const GW=7,GH=7,TW=64,TH=32,ZH=18,OX=305,OY=108;
let sceneFrame=0,sceneTimer=null,city=null;
const FW=[];
function iso(x,y,z){z=z||0;return [OX+(x-y)*TW/2,OY+(x+y)*TH/2-z*ZH];}
function poly(pts,fill,stroke,lw){
 CX.beginPath();CX.moveTo(pts[0][0],pts[0][1]);
 for(let i=1;i<pts.length;i++)CX.lineTo(pts[i][0],pts[i][1]);
 CX.closePath();if(fill){CX.fillStyle=fill;CX.fill();}
 if(stroke){CX.strokeStyle=stroke;CX.lineWidth=lw||1;CX.stroke();}
}
function tile(x,y,fill){poly([iso(x,y,0),iso(x+1,y,0),iso(x+1,y+1,0),iso(x,y+1,0)],fill,'rgba(0,0,0,0.18)');}
function box(x0,y0,x1,y1,h,cTop,cL,cR){
 const p=(x,y,z)=>iso(x,y,z);
 poly([p(x0,y0,h),p(x1,y0,h),p(x1,y1,h),p(x0,y1,h)],cTop);
 poly([p(x0,y1,0),p(x1,y1,0),p(x1,y1,h),p(x0,y1,h)],cL);
 poly([p(x1,y0,0),p(x1,y1,0),p(x1,y1,h),p(x1,y0,h)],cR);
}
function zoneAt(x,y){
 if(y===6)return x<=1?'river':'port';
 if(x===3&&y===3)return 'monument';
 if(x>=2&&x<=4&&y>=2&&y<=4)return 'plaza';
 if(x>=5&&y>=4)return 'market';
 if(x>=4&&y<=3)return 'industry';
 if(x<=1&&y>=2)return 'housing';
 if(x<=3&&y<=1)return 'admin';
 return 'garden';
}
const ZCOL={river:'#16303f',port:'#3a3428',monument:'#40342c',plaza:'#3d3530',
 market:'#2a1e2e',industry:'#2c2620',housing:'#28303a',admin:'#2e2430',garden:'#1e3324'};
function clamp01(v){return Math.max(0,Math.min(1,v));}
function met(key,city){
 const c=city;if(!c)return 0;
 const to=(c.metrics&&c.metrics[key])||0;
 if(c.kind==='start')return to*0.45;
 const p=c.prev?((c.prev[key])||0):to;
 if(!c.prev||p===to)return to;
 const t=clamp01((performance.now()-c.t0)/1600);
 const e=1-Math.pow(1-t,3);
 return p+(to-p)*e;
}
function hash2(x,y){let h=(x*374761393+y*668265263+1013904223)>>>0;h=(h^(h>>13))*1274126177>>>0;return ((h^(h>>16))>>>0)/4294967295;}
function smoke(bx,by,z,f,i){
 for(let k=0;k<3;k++){
  const t=((f*0.045+i*0.37+k*0.33)%1);
  const px=bx+Math.sin((f+k*23+i*11)/9)*0.14,py=by+Math.cos((f+k*17+i*5)/11)*0.05;
  const pt=iso(px,py,z+t*2.4);
  CX.fillStyle=`rgba(160,150,140,${(1-t)*0.4})`;
  CX.beginPath();CX.arc(pt[0],pt[1],2.5+t*6,0,7);CX.fill();
 }
}
function windows(x0,x1,y,h,cols,rows,lit,color){
 const A=iso(x0,y,0),B=iso(x1,y,0),D=iso(x0,y,h),C=iso(x1,y,h);
 for(let i=0;i<cols;i++)for(let j=0;j<rows;j++){
  if(hash2(i*31+j*17,j*7+i*3)>lit)continue;
  const u0=(i+0.22)/cols,u1=(i+0.78)/cols,v0=(j+0.22)/rows,v1=(j+0.78)/rows;
  const pt=(u,v)=>{
   const bx=A[0]+(B[0]-A[0])*u,by=A[1]+(B[1]-A[1])*u;
   const tx=D[0]+(C[0]-D[0])*u,ty=D[1]+(C[1]-D[1])*u;
   return [bx+(tx-bx)*v,by+(ty-by)*v];
  };
  poly([pt(u0,v0),pt(u1,v0),pt(u1,v1),pt(u0,v1)],color);
 }
}
function drawIndustry(x,y,v,f){
 const m=clamp01(v/100);
 const n=1+Math.round(m*3);
 for(let i=0;i<n;i++){
  const bx=x+0.5+((i%2)?0.2:-0.2),by=y+0.5+(((i*7)%3)-1)*0.15;
  const h=1+Math.round(m*3)+(i===0?1:0);
  box(bx-0.27,by-0.27,bx+0.27,by+0.27,h,'#6a4a38','#463026','#38261e');
  box(bx+0.1,by-0.32,bx+0.26,by-0.16,h+0.8,'#7a5c48','#4e3a2c','#3c2c22');
  if(m>0.35)smoke(bx+0.18,by-0.24,h+0.8,f,i);
 }
}
function drawHousing(x,y,v){
 const m=clamp01(v/100);
 const h=1+Math.round(m*3);
 box(x+0.18,y+0.18,x+0.82,y+0.82,h,'#5a6a7a','#3c4a58','#2c3644');
 windows(x+0.18,x+0.82,y+0.82,h,4,Math.max(1,Math.round(h*1.4)),clamp01(m*1.15),'#ffd98a');
 if(m<=0.25){
  for(let i=0;i<5;i++){const p=iso(x+0.3+hash2(i,9)*0.4,y+0.55+hash2(i,3)*0.3,0);
   CX.fillStyle='#8a3a3a';CX.beginPath();CX.arc(p[0],p[1],1.8,0,7);CX.fill();}
 }
}
function drawAdmin(x,y,v,f){
 const m=clamp01(v/100);
 const h=2+Math.round(m*2);
 box(x+0.22,y+0.22,x+0.78,y+0.78,h,'#6a3a3a','#46262a','#341a20');
 const top=iso(x+0.5,y+0.5,h);
 CX.strokeStyle='#c9b08a';CX.lineWidth=1.5;
 CX.beginPath();CX.moveTo(top[0],top[1]);CX.lineTo(top[0],top[1]-16);CX.stroke();
 const flap=m>0.3?Math.sin(f*0.35)*3:8;
 CX.fillStyle=m>0.3?'#c03030':'#7a4a4a';
 CX.beginPath();CX.moveTo(top[0],top[1]-16);CX.lineTo(top[0]+14,top[1]-13+flap*0.3);CX.lineTo(top[0],top[1]-9);CX.closePath();CX.fill();
}
function star(cx,cy,r,color){
 CX.fillStyle=color;CX.beginPath();
 for(let i=0;i<10;i++){const a=-Math.PI/2+i*Math.PI/5;const rr=i%2?r*0.45:r;
  const px=cx+Math.cos(a)*rr,py=cy+Math.sin(a)*rr;i?CX.lineTo(px,py):CX.moveTo(px,py);}
 CX.closePath();CX.fill();
}
function drawMonument(x,y,plan,f){
 const p=clamp01(plan/100);
 const stage=p>=0.9?4:p>=0.65?3:p>=0.35?2:p>=0.1?1:0;
 box(x+0.62,y+0.62,x+0.88,y+0.88,0.35,'#5a5048','#3e3833','#2e2a26');
 if(stage>=1){for(const [ox,oy]of[[0.68,0.68],[0.82,0.68],[0.68,0.82],[0.82,0.82]])
  box(x+ox-0.03,y+oy-0.03,x+ox+0.03,y+oy+0.03,1.1,'#8a7a68','#5e5044','#463c34');}
 if(stage>=2)box(x+0.58,y+0.58,x+0.92,y+0.92,2.0,'#9a8a76','#6a5c4e','#50463c');
 if(stage>=3){box(x+0.64,y+0.64,x+0.86,y+0.86,2.9,'#a8987e','#705c4c','#54483c');
  const top=iso(x+0.75,y+0.75,2.9);CX.strokeStyle='#c9b08a';CX.lineWidth=1.5;
  CX.beginPath();CX.moveTo(top[0],top[1]);CX.lineTo(top[0],top[1]-10);CX.stroke();}
 if(stage>=4){const top=iso(x+0.75,y+0.75,3.6);
  const pulse=0.75+0.25*Math.sin(f*0.4);CX.save();CX.globalAlpha=pulse;
  CX.shadowColor='#e83a3a';CX.shadowBlur=10;star(top[0],top[1],5,'#e83a3a');CX.restore();}
}
function drawPort(x,y,r,f){
 const m=clamp01(r/100);
 const n=1+Math.round(m*2);
 for(let i=0;i<n;i++){
  const cx0=x+0.2+i*0.3,cy0=y+0.25;
  const base=iso(cx0,cy0,0),top=iso(cx0,cy0,2.6);
  CX.strokeStyle='#8a94a8';CX.lineWidth=2;
  CX.beginPath();CX.moveTo(base[0],base[1]);CX.lineTo(top[0],top[1]);CX.stroke();
  CX.beginPath();CX.moveTo(top[0]-12,top[1]+4);CX.lineTo(top[0]+12,top[1]-2);CX.stroke();
 }
 for(let i=0;i<Math.round(m*6);i++){
  const cols=['#a05038','#3a6a8a','#6a8a3a','#8a7a3a'];
  box(x+0.15+(i%4)*0.16,y+0.6+Math.floor(i/4)*0.16,x+0.27+(i%4)*0.16,y+0.72+Math.floor(i/4)*0.16,0.5,cols[i%4],'#3a3430','#2c2824');
 }
}
function drawMarket(x,y,bm){
 const n=1+Math.round(bm/28);
 for(let i=0;i<n;i++){
  const tx=x+0.2+hash2(i,44)*0.6,ty=y+0.2+hash2(i,77)*0.6;
  const a=iso(tx-0.2,ty,0),b=iso(tx+0.2,ty,0),c=iso(tx,ty+0.2,0),d=iso(tx,ty-0.2,0);
  const h=0.5+hash2(i,5)*0.4;
  poly([a,b,[c[0],c[1]-h*ZH],[d[0],d[1]-h*ZH]],'#5a3a5e');
  poly([[a[0],a[1]],[b[0],b[1]],[b[0],b[1]-h*ZH*0.4],[a[0],a[1]-h*ZH*0.4]],'#4a2f4e');
 }
 const g=CX.createRadialGradient(iso(x+0.5,y+0.5,0)[0],iso(x+0.5,y+0.5,0)[1],4,iso(x+0.5,y+0.5,0)[0],iso(x+0.5,y+0.5,0)[1],60);
 g.addColorStop(0,`rgba(160,60,160,${0.12+bm/600})`);g.addColorStop(1,'rgba(160,60,160,0)');
 CX.fillStyle=g;CX.fillRect(0,0,610,440);
}
function drawPlaza(x,y,m,f){
 if((x+y)%2===0){tile(x,y,'#45403a');return;}
 tile(x,y,'#3d3530');
}
function drawRiver(x,y,f){
 tile(x,y,'#16303f');
 const w=Math.sin(f*0.15+x*2+y)*3;
 const a=iso(x+0.2,y+0.5,0.02),b=iso(x+0.8,y+0.5,0.02);
 CX.strokeStyle='rgba(90,160,200,0.4)';CX.lineWidth=1.5;
 CX.beginPath();CX.moveTo(a[0],a[1]+w);CX.lineTo(b[0],b[1]+w);CX.stroke();
}
function drawPark(x,y,sup){
 tile(x,y,'#24402a');
 const n=1+Math.round(sup/40);
 for(let i=0;i<n;i++){
  const tx=x+0.25+hash2(i,x+y)*0.5,ty=y+0.25+hash2(i,y*3+x)*0.5;
  const p=iso(tx,ty,0);CX.fillStyle='#3a2c1c';CX.fillRect(p[0]-1,p[1]-6,2,6);
  CX.fillStyle='#2e5a34';CX.beginPath();CX.arc(p[0],p[1]-9,4+hash2(i,2)*2,0,7);CX.fill();
 }
}
function drawGarden(x,y,sup){
 tile(x,y,'#1e3324');
 for(let i=0;i<3;i++){const p=iso(x+0.3+hash2(i,x)*0.4,y+0.3+hash2(i,y)*0.4,0);
  CX.fillStyle=i%2?'#c9a86a':'#b05050';CX.beginPath();CX.arc(p[0],p[1],1.6,0,7);CX.fill();}
}
function drawPortTile(x,y){tile(x,y,'#3a3428');}
const ANCHOR_KEY={production:1,support:1,discipline:1,reserves:1,blackMarket:1,planProgress:1};
function drawZone(x,y,z,m,sup,plan,res,bm,f){
 if(z==='river')drawRiver(x,y,f);
 else if(z==='port'){drawPortTile(x,y);drawPort(x,y,res,f);}
 else if(z==='monument')drawMonument(x,y,plan,f);
 else if(z==='plaza')drawPlaza(x,y,sup);
 else if(z==='market'){tile(x,y,'#2a1e2e');if(bm>15&&(x+y)%2===0)drawMarket(x,y,bm);}
 else if(z==='industry'){tile(x,y,'#2c2620');drawIndustry(x,y,m.production,f);}
 else if(z==='housing'){tile(x,y,'#28303a');drawHousing(x,y,m.support);}
 else if(z==='admin'){tile(x,y,'#2e2430');drawAdmin(x,y,m.discipline,f);}
 else if(z==='garden')drawGarden(x,y,sup);
}
function anchorPos(key){
 const A={planProgress:[3,3,4],production:[5,1,4],support:[0,4,3],discipline:[1,0,4],reserves:[4,6,2],blackMarket:[6,5,2]};
 const a=A[key]||[3,3,2];return iso(a[0]+0.5,a[1]+0.5,a[2]);
}
function drawCity(){
 if(!CX||!city)return;
 const w=610,h=442,f=sceneFrame;
 const m={production:met('production',city),support:met('support',city),discipline:met('discipline',city),reserves:met('reserves',city),blackMarket:met('blackMarket',city),planProgress:met('planProgress',city)};
 const sup=m.support,plan=m.planProgress,res=m.reserves,bm=m.blackMarket;
 CX.clearRect(0,0,w,h);
 const bg=CX.createLinearGradient(0,0,0,h);bg.addColorStop(0,'#1a2030');bg.addColorStop(1,'#0b0e16');
 CX.fillStyle=bg;CX.fillRect(0,0,w,h);
 // ground pass
 const cells=[];
 for(let s=0;s<=12;s++)for(let x=Math.max(0,s-6);x<=Math.min(6,s);x++){const y=s-x;if(y<0||y>6)continue;cells.push([x,y]);}
 for(const [x,y]of cells){
  const z=zoneAt(x,y);
  if(z==='plaza'&&(x===2||x===4)&&(y===2||y===4)){tile(x,y,'#24402a');continue;}
  tile(x,y,ZCOL[z]);
 }
 // building pass (same painter order)
 for(const [x,y]of cells){
  const z=zoneAt(x,y);
  if(z==='plaza'&&(x===2||x===4)&&(y===2||y===4)){drawPark(x,y,sup);continue;}
  drawZone(x,y,z,m,sup,plan,res,bm,f);
 }
 // citizens in plaza when support is healthy
 if(sup>50&&city.kind!=='start'){
  const n=Math.min(8,Math.round(sup/14));
  CX.fillStyle='#d8c8b0';
  for(let i=0;i<n;i++){
   const a=f*0.03+i*2.1,r=0.4+0.35*Math.sin(i*3+f*0.02);
   const px=3+Math.cos(a)*r*1.4,py=3+Math.sin(a)*r*1.4;
   const p=iso(px,py,0.06);CX.beginPath();CX.arc(p[0],p[1],1.8,0,7);CX.fill();
  }
 }
 // trucks on the ring road when industry runs
 if(m.production>30){
  CX.fillStyle='#c05038';
  for(let t=0;t<2;t++){
   const u=((f*0.006+t*0.5)%1);
   const per=4*7;const d=u*per;
   let px,py;
   if(d<7){px=0.5+d;py=6.5;}else if(d<14){px=6.5;py=6.5-(d-7);}else if(d<21){px=6.5-(d-14);py=0.5;}else{px=0.5;py=0.5+(d-21);}
   const p=iso(px,py,0.08);CX.fillRect(p[0]-2,p[1]-3,4,3);
  }
 }
 // protest crowd when support collapses
 if(sup<=25&&city.kind!=='start'){
  CX.fillStyle='#a03030';
  for(let i=0;i<7;i++){const p=iso(0.4+hash2(i,17)*0.5,4.6+hash2(i,29)*0.5,0.05);
   CX.beginPath();CX.arc(p[0],p[1],1.7,0,7);CX.fill();}
 }
 // window-light dimming when reserves collapse
 if(res<=10){CX.fillStyle='rgba(4,6,12,0.4)';CX.fillRect(0,0,w,h);
  CX.fillStyle='rgba(232,127,127,0.8)';CX.font='10px sans-serif';CX.fillText('停電注意：外貨準備の枯渇',8,h-8);}
 // black market warning vignette
 if(bm>=50){
  CX.strokeStyle=`rgba(200,60,160,${0.4+0.3*Math.sin(f*0.2)})`;CX.lineWidth=6;CX.strokeRect(3,3,w-6,h-6);
  CX.fillStyle='#e8a0d8';CX.font='bold 12px sans-serif';CX.fillText('⚠ 闇市場が拡大中',w-140,20);
 }
 // turn stamp + growing highlight + floating deltas (first ~3s)
 if(city.kind==='turn'){
  const el=(performance.now()-city.t0)/1000;
  if(el<3){
   const a=el<2.4?1:(3-el)/0.6;
   CX.save();CX.translate(w/2,64);CX.rotate(-0.09);CX.globalAlpha=a;
   CX.fillStyle='rgba(212,160,23,0.92)';CX.strokeStyle='#7a5a10';CX.lineWidth=2;
   CX.font='bold 24px sans-serif';
   CX.fillRect(-72,-20,144,40);CX.strokeRect(-72,-20,144,40);
   CX.fillStyle='#241a04';CX.font='bold 22px sans-serif';CX.textAlign='center';CX.fillText('法案可決！',0,8);CX.textAlign='left';
   CX.restore();
   for(const k of METRIC_KEYS){const d=city.deltas[k];if(!d)continue;
    const p=anchorPos(k);const t=el/3;
    CX.globalAlpha=a*(1-t*0.4);CX.fillStyle=d>0?'#7fd48a':'#e87f7f';
    CX.font='bold 14px sans-serif';CX.fillText(`${d>0?'+':''}${d}`,p[0]-8,p[1]-26-t*22);
    CX.globalAlpha=1;
    // highlight changed zone tiles
    const A={planProgress:[3,3],production:[5,1],support:[0,4],discipline:[1,0],reserves:[4,6],blackMarket:[6,5]};
    const zz=A[k];if(zz){const hp=iso(zz[0],zz[1],0),hq=iso(zz[0]+1,zz[1]+1,0);
     CX.strokeStyle=`rgba(244,217,160,${0.5+0.4*Math.sin(f*0.5)})`;CX.lineWidth=2;
     CX.strokeRect(Math.min(hp[0],hq[0])-8,Math.min(hp[1],hq[1])-8,Math.abs(hq[0]-hp[0])+16,Math.abs(hq[1]-hp[1])+16);}
   }
  }
 }
 // warning pins for fired events
 if(city.events&&city.events.length){
  for(const e of city.events){
   const key=e.metric&&ANCHOR_KEY[e.metric]?e.metric:null;
   if(!key)continue;
   const p=anchorPos(key);const blink=(f%24)<12;
   if(!blink)continue;
   CX.fillStyle='#e83a3a';CX.font='bold 15px sans-serif';CX.fillText('⚠',p[0]-4,p[1]-30);
   CX.font='10px sans-serif';CX.fillStyle='#f0c7a8';CX.fillText(String(e.text||'').slice(0,12),p[0]-26,p[1]-44);
  }
 }
 // end banner
 if(city.kind==='end'){
  const achieved=city.finalStatus==='plan_achieved';
  const collapse=String(city.finalStatus||'').indexOf('collapse_')===0;
  const col=achieved?'#d4a017':collapse?'#a02020':'#b08020';
  const bgc=achieved?'rgba(42,31,8,0.92)':collapse?'rgba(32,8,8,0.92)':'rgba(32,24,8,0.92)';
  CX.fillStyle=bgc;CX.strokeStyle=col;CX.lineWidth=2;
  CX.beginPath();CX.roundRect(w/2-190,14,380,36,8);CX.fill();CX.stroke();
  CX.fillStyle=col;CX.font='bold 16px sans-serif';CX.textAlign='center';
  CX.fillText(city.finalStatusText||'閉会',w/2,38);CX.textAlign='left';
  if(achieved&&f%5===0){
   FW.push({x:w/2+(Math.random()-0.5)*300,y:60+Math.random()*80,vx:(Math.random()-0.5)*2,vy:-1-Math.random()*2,life:40,c:['#ffd98a','#e87f7f','#7fd48a','#8fa8e8'][FW.length%4]});
  }
 }
 // fireworks update/draw
 for(let i=FW.length-1;i>=0;i--){const p=FW[i];p.x+=p.vx;p.y+=p.vy;p.vy+=0.04;p.life--;
  if(p.life<=0){FW.splice(i,1);continue;}
  CX.globalAlpha=p.life/40;CX.fillStyle=p.c;CX.beginPath();CX.arc(p.x,p.y,1.6,0,7);CX.fill();CX.globalAlpha=1;
 }
}
function sceneTick(){
 if(document.hidden)return;
 sceneFrame++;
 drawCity();
}
function startScene(){if(sceneTimer)clearInterval(sceneTimer);sceneTimer=setInterval(sceneTick,100);}
function stopScene(){if(sceneTimer){clearInterval(sceneTimer);sceneTimer=null;}}
document.addEventListener('visibilitychange',function(){if(document.hidden)stopScene();else startScene();});
startScene();

function showUnavailable(on){document.getElementById('unavailable').hidden=!on;}
function effectiveDeltas(turn,before){
 const d={};
 if(!turn||!before)return d;
 for(const key of METRIC_KEYS){d[key]=turn.metricsAfter[key]-before[key];}
 return d;
}
function bars(metrics,labels,deltas){
 const host=document.getElementById('bars');host.replaceChildren();
 for(const key of METRIC_KEYS){
  const row=document.createElement('div');row.className='bar-row';
  if(DANGER[key]&&DANGER[key](metrics[key]))row.classList.add('danger');
  const label=document.createElement('span');label.className='bar-label';label.textContent=labels[key]||key;
  const track=document.createElement('span');track.className='bar-track';
  const fill=document.createElement('span');fill.className='bar-fill';fill.style.width=`${metrics[key]}%`;fill.style.background=COLORS[key];
  const value=document.createElement('span');value.className='bar-value';value.textContent=metrics[key];
  const badge=document.createElement('span');badge.className='bar-delta';
  const d=deltas&&deltas[key];
  if(d){badge.textContent=`${d>0?'+':''}${d}`;badge.classList.add(d>0?'up':'down');}
  track.append(fill);row.append(label,track,value,badge);host.append(row);
 }
}
function updateCity(d,index){
 const frame=d.frames[index];
 const isTurn=frame.kind==='turn';
 const turn=isTurn?d.turns[frame.index-1]:null;
 const before=frame.kind==='start'?null:(isTurn?(frame.index===1?d.initialMetrics:d.turns[frame.index-2].metricsAfter):d.finalMetrics);
 const after=frame.kind==='start'?d.initialMetrics:(frame.kind==='end'?d.finalMetrics:turn.metricsAfter);
 const deltas={};
 if(turn&&before)for(const k of METRIC_KEYS)deltas[k]=turn.metricsAfter[k]-before[k];
 city={kind:frame.kind,metrics:after,prev:before,deltas,
  events:turn?turn.events:[],finalStatus:d.finalStatus,finalStatusText:d.finalStatusText,t0:performance.now()};
}
function render(data,index){
 const frame=data.frames[index];
 const isTurn=frame.kind==='turn';
 const isEnd=frame.kind==='end';
 const turn=isTurn?data.turns[frame.index-1]:null;
 const totalTurns=data.turns.length;
 document.getElementById('frame-kind').textContent=isTurn?`第${frame.index}回会議（全${totalTurns}回）`:frame.kind==='start'?'開会':'閉会';
 // 進行中に結果を先出ししない: 最終状態は閉会フレームで初めて表示する
 document.getElementById('status-text').textContent=isEnd?data.finalStatusText:(isTurn?(frame.index<totalTurns?`審議中・残り${totalTurns-frame.index}法案`:'閉会と結果発表を待機中'):'審議の開始を待機中');
 document.getElementById('lawline-text').textContent=frame.heading;
 const cat=document.getElementById('cat');
 cat.hidden=!turn;if(turn)cat.textContent=data.categoryLabels[turn.category]||turn.category;
 const lawinfo=document.getElementById('lawinfo');
 lawinfo.hidden=!turn;
 if(turn){
  document.getElementById('law-summary').textContent=`法律内容: ${turn.summary}`;
  document.getElementById('law-risks').textContent=`懸念: ${turn.risks.join('・')}`;
  document.getElementById('reaction').textContent=`― ${turn.reaction}`;
  document.getElementById('vote-num').textContent=`${turn.votesFor}%`;
  document.getElementById('vote-fill').style.width=`${turn.votesFor}%`;
 }
 const rules=document.getElementById('rules');
 rules.hidden=frame.kind!=='start';
 if(frame.kind==='start'){
  document.getElementById('rules-goal').textContent=`◆ ${data.rules.goal}`;
  document.getElementById('rules-collapse').textContent=`◆ ${data.rules.collapse}`;
  document.getElementById('rules-premise').textContent=`◆ ${data.rules.premise}`;
 }
 const verdict=document.getElementById('verdict');
 verdict.hidden=!isEnd;
 if(isEnd){
  const collapse=data.finalStatus.indexOf('collapse_')===0;
  verdict.className=collapse?'lose':data.finalStatus==='plan_achieved'?'win':'';
  document.getElementById('verdict-main').textContent=data.finalStatusText;
  const movers=[];
  for(const key of METRIC_KEYS){
   const diff=data.finalMetrics[key]-data.initialMetrics[key];
   if(diff)movers.push(`${data.metricLabels[key]} ${data.initialMetrics[key]}→${data.finalMetrics[key]}（${diff>0?'+':''}${diff}）`);
  }
  document.getElementById('verdict-sub').textContent=`全会期の変化: ${movers.join('　')}`;
 }
 const deltas=document.getElementById('deltas');
 if(turn){
  const parts=[];
  for(const key of METRIC_KEYS){if(turn.deltas[key])parts.push(`${data.metricLabels[key]} ${turn.deltas[key]>0?'+':''}${turn.deltas[key]}`);}
  deltas.textContent=`法案の効果: ${parts.length?parts.join('　'):'効果なし'}　／　生産が計画を前倒し ${turn.planGain>=0?'+':''}${turn.planGain}`;
 }else if(isEnd){deltas.textContent='';}
 else{deltas.textContent=frame.text;}
 const metrics=frame.kind==='start'?data.initialMetrics:isEnd?data.finalMetrics:(turn?turn.metricsAfter:data.finalMetrics);
 bars(metrics,data.metricLabels,effectiveDeltas(turn,frame.index===1?data.initialMetrics:data.turns[frame.index-2]?.metricsAfter));
 const events=document.getElementById('events');events.replaceChildren();
 if(turn&&turn.events.length){
  for(const e of turn.events){
   const line=document.createElement('span');line.className='warn';
   const meta=data.warningMeta[e.metric];
   const th=meta?`（${meta.label}が${meta.direction==='up'?'':'下限'}${meta.threshold}を突破）`:'';
   line.textContent=`⚠ ${e.text}${th}`;events.append(line);
  }
 }
 const agenda=document.getElementById('agenda');
 if(turn){agenda.textContent=frame.index<totalTurns?`次の議題: ${data.turns[frame.index].lawName}`:'これが最後の議題。次は閉会と結果発表';}
 else{agenda.textContent=frame.kind==='start'?'':'—— 会期終了 ——';}
 document.getElementById('statusline2').textContent=turn&&frame.index<totalTurns?'状態: 審議続行中':'';
 document.getElementById('telop').textContent=frame.telop||'';
 document.getElementById('caveat').textContent=data.caveatFooter;
 const dots=document.getElementById('page-dots');dots.replaceChildren();
 for(let i=0;i<data.frames.length;i++){const d=document.createElement('i');d.className='page-dot'+(i===index?' on':'');dots.append(d);}
 document.getElementById('counter').textContent=`${index+1} / ${data.frames.length}`;
 updateCity(data,index);
 showUnavailable(false);
}
let data=null;let page=0;let timer=null;let syncError=false;
function progressIndex(payload){
 const progress=payload&&payload.progress;
 if(!progress||!data)return null;
 const value=progress.frame_index;
 if(!Number.isInteger(value)||value<0)return null;
 return Math.min(value,data.frames.length-1);
}
async function poll(){
 try{
  const response=await fetch('/api/lawsim',{cache:'no-store',signal:AbortSignal.timeout(2500)});
  if(!response.ok)throw new Error('unavailable');
  const payload=await response.json();
  if(payload.ok!==true||!Array.isArray(payload.frames)||payload.frames.length<3)throw new Error('invalid');
  const hadData=data!==null;
  data=payload;
  document.getElementById('title').textContent=data.title;
  document.getElementById('republic').textContent=data.republic;
  const goalTag=document.getElementById('goal-tag');
  goalTag.textContent=`目標: ${data.rules.goal.split('→')[0].trim().replace('計画ゲージが','計画')}`;
  goalTag.hidden=false;
  document.getElementById('caveat').textContent=data.caveatFooter;
  const next=progressIndex(payload);
  const recovered=syncError;
  syncError=false;
  if(!hadData){
   page=next===null?0:next;
   render(data,page);
  }else if(next!==null&&next!==page){
   page=next;
   render(data,page);
  }else if(recovered){
   render(data,page);
  }else{
   showUnavailable(false);
  }
 }catch(_){
  // The frames themselves are fixed for the life of one session.  Keep a
  // verified frame visible through one loopback failure; only the small kind
  // label says that synchronization is being retried.
  syncError=data!==null;
  showUnavailable(!syncError);
  document.getElementById('frame-kind').textContent='会議記録を再確認中';
 }
}
setInterval(poll,1000);
poll();
</script></html>
'''

#: The persistent footer repeats the model caveat from the engine's caveats.
CAVEAT_FOOTER = (
    "国家指標の効果は固定の近似則であり、実在する経済・政治の法則や"
    "特定の国の歴史をモデル化したものではない"
)

CATEGORY_LABELS = {
    "economy": "経済",
    "society": "社会",
    "security": "保安",
    "foreign": "外交",
    "culture": "文化",
}

#: Goal/collapse rules shown on the start frame so the viewer can read what
#: the session is trying to do (#5065).  Same rule text the engine enforces.
RULES_TEXT = {
    "premise": "可決した法律が国家指標を動かします（効果は固定の近似則・架空の合成）",
    "goal": "計画ゲージが100に到達 → 五カ年計画達成",
    "collapse": "支持・党規律・外貨のいずれかが0、または闇市場が100 → 政権崩壊",
}


def _votes_for(before: dict, turn: dict) -> int:
    """Deterministic synthetic 採決率, derived only from reviewed turn data.

    Ties the chamber's mood to the same state the engine computed: popular
    laws and a supportive public raise the tally, support-cutting laws lower
    it.  Bounded to [51, 99] because every displayed law is applied by the engine;
    this synthetic tally is not an independent pass/fail decision.
    """

    support_delta = turn["deltas"].get("support", 0)
    value = round(55 + before["support"] * 0.3 + support_delta * 1.2)
    return max(51, min(99, value))


def _reaction(turn: dict) -> str:
    """One deterministic chamber-reaction line per turn (display flavor)."""

    deltas = turn["deltas"]
    support_delta = deltas.get("support", 0)
    if turn["events"]:
        return "議場に緊張が走った"
    if support_delta >= 8:
        return "労働者席が沸き立った"
    if support_delta <= -8:
        return "どよめきと抗議が飛び交った"
    if deltas.get("discipline", 0) >= 8:
        return "保安委員が規律の回復を誇示した"
    if deltas.get("production", 0) >= 8:
        return "計画委員会が増産を祝った"
    if deltas.get("reserves", 0) <= -8:
        return "財務委員が外貨の減少に眉をひそめた"
    return "静かな拍手で可決された"


class LawSimViewError(ValueError):
    """The view request or the stored payload violates a fixed bound."""


def load_payload(payload_file) -> dict:
    """Read the adapter-written session and re-derive everything (fail-closed).

    The payload file is transient runtime state: it exists only while the
    corner is starting and is regenerated on every start. Nothing here writes
    it back out. The stored *session* is the only content; the whole trace is
    rebuilt through the deterministic engine, so a tampered file fails the
    same validation the tests exercise instead of reaching the broadcast.
    """

    try:
        raw = Path(payload_file).read_text(encoding="utf-8")
    except OSError:
        raise LawSimError("lawsim session payload missing") from None
    if len(raw.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise LawSimError("lawsim session payload too large")
    try:
        stored = json.loads(raw)
    except ValueError:
        raise LawSimError("lawsim session payload unreadable") from None
    if not isinstance(stored, dict) or type(stored.get("session_index")) is not int:
        raise LawSimError("lawsim session payload invalid")
    data = parse_session(stored)
    overlay = render_overlay(stored)
    frames = progress_frames(stored)
    entry = validate_status(stored, frames)
    turns_payload = []
    before = dict(overlay["initialMetrics"])
    for turn in overlay["turns"]:
        law = LAWS[turn["lawId"]]
        turns_payload.append(
            {
                "turn": turn["turn"],
                "lawId": turn["lawId"],
                "lawName": turn["lawName"],
                "category": turn["category"],
                "categoryLabel": CATEGORY_LABELS[turn["category"]],
                "summary": law.summary,
                "risks": list(law.risks),
                "deltas": turn["deltas"],
                "planGain": turn["planGain"],
                "events": turn["events"],
                "metricsAfter": turn["metricsAfter"],
                "status": turn["status"],
                "votesFor": _votes_for(before, turn),
                "reaction": _reaction(turn),
            }
        )
        before = turn["metricsAfter"]
    result = {
        "ok": True,
        "corner": CORNER_ID,
        "sessionIndex": stored["session_index"],
        "title": overlay["title"],
        "republic": overlay["republic"],
        "finalStatus": overlay["finalStatus"],
        "finalStatusText": overlay["finalStatusText"],
        "metricLabels": dict(METRIC_LABELS),
        "categoryLabels": dict(CATEGORY_LABELS),
        "rules": dict(RULES_TEXT),
        "warningMeta": {
            metric: {
                "label": METRIC_LABELS[metric],
                "threshold": threshold,
                "direction": direction,
            }
            for metric, threshold, direction, _text in WARNING_THRESHOLDS
        },
        "initialMetrics": overlay["initialMetrics"],
        "finalMetrics": overlay["finalMetrics"],
        "frames": [
            {
                "index": frame["index"],
                "kind": frame["kind"],
                "heading": frame["heading"],
                "text": frame["text"],
            }
            for frame in frames
        ],
        "turns": turns_payload,
        "statusEntry": entry,
        "caveatFooter": CAVEAT_FOOTER,
        "pageSeconds": PAGE_SECONDS,
    }
    result["frames"] = [
        {**frame, "telop": frame_story(result, position)}
        for position, frame in enumerate(result["frames"])
    ]
    return result


def load_progress(progress_file) -> dict | None:
    """Read the corner-owned current frame pointer, fail-open when absent."""
    if progress_file is None:
        return None
    try:
        raw = Path(progress_file).read_bytes()
        if len(raw) > MAX_PROGRESS_BYTES:
            return None
        value = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if (not isinstance(value, dict)
            or type(value.get("frame_index")) is not int
            or isinstance(value.get("frame_index"), bool)
            or value["frame_index"] < 0
            or type(value.get("speaking")) is not bool
            or type(value.get("updated_at")) not in (int, float)
            or isinstance(value.get("updated_at"), bool)
            or not math.isfinite(value["updated_at"])):
        return None
    return {"frame_index": value["frame_index"], "speaking": value["speaking"],
            "updated_at": value["updated_at"]}


def handler_for(payload: dict, runtime_id: str = "preview", *, generation=None,
                lease_id=None, progress_file=None) -> type:
    if not isinstance(runtime_id, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", runtime_id) is None:
        raise LawSimViewError("invalid runtime id")
    if generation is not None and (type(generation) is not int or generation < 1):
        raise LawSimViewError("invalid generation")
    if lease_id is not None:
        try:
            if not isinstance(lease_id, str) or str(uuid.UUID(lease_id)) != lease_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise LawSimViewError("invalid lease id") from None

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
            if self.path != "/api/lawsim":
                self.reply(404, b"not found", "text/plain; charset=utf-8")
                return
            data = dict(payload)
            data.update(runtime_id=runtime_id, generation=generation, lease_id=lease_id)
            progress = load_progress(progress_file)
            if progress is not None:
                data["progress"] = progress
            self.reply(200, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    return Handler


def serve(payload: dict, *, port: int = DEFAULT_PORT, runtime_id: str = "preview",
          generation=None, lease_id=None, progress_file=None) -> None:
    if type(port) is not int or not 1024 <= port <= 65535:
        raise LawSimViewError("invalid port")
    # No --host switch: the listener can never bind publicly by configuration.
    with ThreadingHTTPServer(
        ("127.0.0.1", port),
        handler_for(payload, runtime_id, generation=generation, lease_id=lease_id,
                    progress_file=progress_file),
    ) as server:
        server.serve_forever(poll_interval=0.2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="共産主義法律シミュレーターの読み取り専用画面")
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
    except (OSError, LawSimViewError, LawSimError):
        # Fixed, non-sensitive line only.
        print(json.dumps({"ok": False, "reason": "view-unavailable"}))
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
