"""Loopback-only broadcast view for the Tsuitate beta bot.

The browser never receives the beta-control capability.  This process calls the
existing HMAC bridge server-side and projects only its reviewed status fields.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path

from .tsuitate_show import read_show, show_view
from .tsuitate_beta_control import (
    ControlError,
    call_beta_control,
    project_game_result,
    project_player_view,
)

DEFAULT_PORT = 8804
VIEW_NAME = "tsuitate-view"

HTML = """<!doctype html><html lang="ja" translate="no"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="google" content="notranslate">
<title>AI衝立将棋</title>
<style>
html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#101317;color:#f4f5f7;font-family:system-ui,-apple-system,sans-serif}
main{position:absolute;width:960px;height:540px;transform-origin:top left;overflow:hidden;box-sizing:border-box;padding:28px 38px;display:grid;grid-template-columns:430px 1fr;gap:42px;background:linear-gradient(135deg,#151a20,#0d1014)}
h1{font-size:38px;line-height:1.05;margin:0 0 7px}.sub{color:#aeb7c2;font-size:16px;margin-bottom:18px}
.fog{width:400px;height:400px;box-sizing:border-box;border:2px solid #64583f;background:repeating-linear-gradient(0deg,rgba(215,190,137,.07) 0,rgba(215,190,137,.07) 43px,rgba(215,190,137,.18) 44px),repeating-linear-gradient(90deg,rgba(215,190,137,.07) 0,rgba(215,190,137,.07) 43px,rgba(215,190,137,.18) 44px);display:flex;align-items:center;justify-content:center;text-align:center;padding:42px;color:#d6c7a8;font-size:24px;font-weight:750;line-height:1.5}
.state{font-size:38px;font-weight:800;line-height:1.15;margin:8px 0 24px}.bad{color:#ffb1b1}.wait{color:#c5cbd3}
.result{display:none;margin:0 0 18px;border:1px solid #4a5a3f;border-radius:10px;padding:12px 16px;background:rgba(120,170,110,.12)}
.result.on{display:block}.result .rk{font-size:14px;color:#9fb59a}.result .rv{font-size:26px;font-weight:800;margin-top:2px}
.result .rd{font-size:15px;color:#c5cbd3;margin-top:4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px 22px;font-size:20px}.result+.grid{margin-top:0}.wide{grid-column:1/-1}.k{color:#98a3af;font-size:14px}.v{font-weight:650;line-height:1.35}
.panel{border-top:1px solid #2a3038;padding-top:16px;margin-top:20px}.note{margin-top:18px;color:#98a3af;font-size:14px;line-height:1.55}
.kifu{display:none}
body.reviewing main{display:block;padding:20px 24px}
body.reviewing main>section{display:none}
body.reviewing .kifu{height:500px;display:grid;grid-template-columns:351px minmax(0,1fr);grid-template-rows:42px 34px 351px 34px;gap:8px 20px}
.kifu .head{grid-column:1/-1;display:flex;align-items:baseline;justify-content:space-between;gap:20px;border-bottom:1px solid #343c46;padding-bottom:6px}
.kifu .head b{font-size:24px}.kifu .head span{color:#aeb7c2;font-size:13px;text-align:right}
.board{grid-column:1;grid-row:3;width:351px;height:351px;box-sizing:border-box;display:grid;grid-template-columns:repeat(9,1fr);grid-template-rows:repeat(9,1fr);border:2px solid #64583f;background:#d8bb82}
.sq{box-sizing:border-box;border-right:1px solid #8b744d;border-bottom:1px solid #8b744d;display:flex;align-items:center;justify-content:center;background:#dfc38b;color:#2c2418;font-size:20px;font-weight:800;line-height:1}
.sq.gote{transform:rotate(180deg)}
.sq.own{color:#18336f;text-shadow:0 0 1px rgba(255,255,255,.75)}
.sq.opp{color:#711f18}
.sq.hl-own-to{background:#c9d9a8;box-shadow:inset 0 0 0 3px #5d9a54}
.sq.hl-own-from{background:#dfd19c;box-shadow:inset 0 0 0 2px #85aa72}
.sq.hl-opp-to{background:#e5b39f;box-shadow:inset 0 0 0 3px #c75e45}
.sq.hl-opp-from{background:#dfc49a;box-shadow:inset 0 0 0 2px #c58a67}
.sq.hl-foul-to{background:#ebc46f;box-shadow:inset 0 0 0 3px #d97722}
.sq.hl-foul-from{background:#dfc38b;box-shadow:inset 0 0 0 2px dashed #d97722}
.sq.end-king{outline:3px solid #e6473d;outline-offset:-4px}
.sq.end-attacker{outline:3px solid #ffd35c;outline-offset:-6px}
.sq.promoted{outline:2px solid #7b5bd6;outline-offset:-4px}
.sq.dropped{outline:2px dashed #3e8fa8;outline-offset:-4px}
@keyframes capturePulse{0%{box-shadow:inset 0 0 0 4px #ffd35c,0 0 0 rgba(255,211,92,.8)}55%{box-shadow:inset 0 0 0 4px #ff784f,0 0 12px rgba(255,120,79,.65)}100%{box-shadow:inset 0 0 0 2px #b84732,0 0 0 rgba(255,120,79,0)}}
.sq.cap{animation:capturePulse 1.1s ease-out 1}
.ph{grid-column:1;height:34px;box-sizing:border-box;border:1px solid #343c46;border-radius:8px;padding:5px 8px;background:rgba(255,255,255,.045);display:flex;align-items:center;gap:7px;min-width:0;font-size:12px;color:#d5dce4}
.ph.top{grid-row:2}.ph.bottom{grid-row:4;border-color:#526b9e}
.ph b{white-space:nowrap;font-size:13px;max-width:210px;overflow:hidden;text-overflow:ellipsis}.ph.own b{color:#9ebaff}.ph.opp b{color:#e7a39b}
.ph .hand{display:flex;flex-wrap:wrap;gap:3px;min-width:0;overflow:hidden;white-space:nowrap}
.ph .hand span{border-radius:4px;padding:1px 4px;background:rgba(216,187,130,.16);color:#f0dfb6}
.ph .event{margin-left:auto;flex:1;min-width:0;overflow:hidden;white-space:nowrap;text-align:right;text-overflow:ellipsis;font-weight:800;color:#ffd782}
.side{grid-column:2;grid-row:2/5;min-width:0;display:flex;flex-direction:column;gap:8px}
.stat{display:flex;flex-wrap:wrap;gap:2px 16px;min-width:0;font-size:13px;color:#aeb7c2;line-height:1.45}
.stat span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stat i{font-style:normal;color:#98a3af;margin-right:4px;font-size:12px}
.notice{flex:0 0 auto;box-sizing:border-box;border-radius:7px;padding:2px 8px;background:rgba(255,255,255,.045);font-size:12px;line-height:18px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-left:3px solid transparent;color:#e7edf3}.notice b{font-weight:800;margin-right:4px}.notice.foul{border-left-color:#c96b5d;background:rgba(184,95,45,.16);color:#ffe1b5}.notice.end{border-left-color:#d8bb82;background:rgba(216,187,130,.14);color:#ffe7b8}
.moves{flex:1 1 auto;min-height:0;overflow:hidden;display:flex;flex-direction:column;justify-content:flex-start;gap:3px;font-size:14px}
.mv{flex:0 0 auto;font-size:14px;line-height:1.35;padding:3px 8px;border-radius:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-left:3px solid transparent}.mv.cur{background:rgba(216,187,130,.18);font-weight:800}.mv.own{border-left-color:#6f91dd}.mv.opp{border-left-color:#c96b5d}.mv .who{display:inline-block;width:2.2em;color:#98a3af;font-size:11px}.mv.own .who{color:#9ebaff}.mv.opp .who{color:#e7a39b}
.cmt{min-height:76px;max-height:118px;overflow:hidden;box-sizing:border-box;border:1px solid #343c46;border-radius:10px;padding:8px 12px;background:rgba(255,255,255,.035)}
.cmt-text{max-height:100px;overflow:hidden;font-size:14px;line-height:20px;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:5}
</style>
<main id="stage">
<section><h1>AI衝立将棋</h1><div class="sub">公開配信向け spectator view</div><div class="fog">対局中の駒配置・持ち駒は<br>公平性のため配信しません</div></section>
<section>
<div id="state" class="state wait">接続確認中…</div>
<div id="result" class="result">
<div class="rk">勝敗</div><div id="rv-outcome" class="rv">-</div>
<div class="rd"><span id="rv-reason">-</span> / <span id="rv-moves">-</span></div>
</div>
<div class="grid">
<div><span class="k">Brain</span><br><span id="brain" class="v">-</span></div>
<div><span class="k">手数</span><br><span id="move" class="v">-</span></div>
<div><span class="k">同志AIの先後</span><br><span id="color" class="v">-</span></div>
<div><span class="k">手番</span><br><span id="turn" class="v">-</span></div>
<div class="wide"><span class="k">時計（取得時点）</span><br><span id="clocks" class="v">-</span></div>
</div>
<div class="panel"><span class="k">対局状態</span><br><span id="game" class="v">-</span></div>
<div class="note">対局中の駒配置・持ち駒は公開しません。終局後の感想戦では、検証済みの公開棋譜から対象局面の盤面だけを表示します。</div>
</section>
<div id="kifu" class="kifu"></div>
</main>
<script>
function fit(){const s=Math.min(innerWidth/960,innerHeight/540),stage=document.getElementById("stage");stage.style.transform="scale("+s+")";stage.style.left=Math.max(0,(innerWidth-960*s)/2)+"px";stage.style.top=Math.max(0,(innerHeight-540*s)/2)+"px";}
fit();addEventListener("resize",fit);
const labels={stopped:"待機中",queued:"対戦相手を待っています",playing:"対局中",draining:"終局後に停止します",finished:"対局終了",queue_timeout:"対戦相手が見つかりませんでした",paused:"結果確認待ち"};
const colorLabel={sente:"先手",gote:"後手"};
const outcomeLabel={win:"同志AIの勝ち",loss:"同志AIの負け",draw:"引き分け",unknown:"結果未確定"};
const reasonLabel={normal:"通常終了",checkmate:"詰み",stalemate:"stalemate",resign:"投了",timeout:"時間切れ",foul_limit:"反則回数上限負け",repetition:"千日手",draw:"引き分け",aborted:"中止",disconnect:"通信断",transport_error:"通信エラー",protocol_error:"通信エラー",storage_error:"保存エラー",interrupted:"中断",no_move:"指し手なし",unknown:"理由未確定"};
function clock(ms){if(typeof ms!=="number")return "-";const sec=Math.max(0,Math.floor(ms/1000)),m=Math.floor(sec/60),s=sec%60;return m+":"+String(s).padStart(2,"0");}
function apply(d){
 const state=document.getElementById("state");state.textContent=d.ok?(labels[d.state]||"状態確認中"):"制御接続を確認できません";state.className="state "+(d.ok?"":"bad");
 document.getElementById("brain").textContent=d.brainVersion||"-";document.getElementById("game").textContent=d.gameActive?"進行中":(d.readyForNextRun?"次局開始可":"待機");
 const v=d.spectatorView||null;
 document.getElementById("move").textContent=v?String(v.moveNumber):"-";
 document.getElementById("color").textContent=v?(colorLabel[v.yourColor]||v.yourColor):"-";
 document.getElementById("turn").textContent=v?(colorLabel[v.turn]||v.turn):"-";
 document.getElementById("clocks").textContent=v?("先手 "+clock(v.clocks.senteMs)+" / 後手 "+clock(v.clocks.goteMs)):"-";
 // The settled result is public once the match ended, so it is safe to show.
 // Nothing about the board, the moves or the opponent is ever derived here.
 const r=d.gameResult||null;
 document.getElementById("result").className=r?"result on":"result";
 if(r){
  document.getElementById("rv-outcome").textContent=outcomeLabel[r.outcome]||"結果未確定";
  document.getElementById("rv-reason").textContent=(reasonLabel[r.reason]||"理由未確定")+(r.resultConfidence==="verified"?"":"（未検証）");
  document.getElementById("rv-moves").textContent=String(r.moveNumber)+"手まで";
 }
}
const PIECE={P:"歩",L:"香",N:"桂",S:"銀",G:"金",B:"角",R:"飛",K:"玉"};
const PROM={P:"と",L:"成香",N:"成桂",S:"成銀",B:"馬",R:"龍",K:"玉"};
// 感想戦のステータス strip: 公開済みの検証済み事実だけを表示する。
const statLabel={rating:"レート",clock:"考慮時間",fouls:"反則",shapes:"成打"};
const MAX_VISIBLE_MOVES=9;
let kifu=null,kifuLease=null,lastKifuKey="";
function esc(value){
 return String(value==null?"":value).replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}
function square(code,viewer,extra){
 const cls=extra?" "+extra:"";
 if(code===".."||code.length<2)return '<div class="sq'+cls+'"></div>';
 const ch=code[1],role=ch.toUpperCase(),side=ch===role?"sente":"gote";
 const away=side!==viewer,owner=side===viewer?"own":"opp";
 const name=code[0]==="+"?(PROM[role]||"?"):(PIECE[role]||"?");
 return '<div class="sq '+owner+(away?" gote":"")+cls+'">'+name+'</div>';
}
function sqIndex(sq){return (sq.charCodeAt(1)-97)*9+(9-Number(sq[0]));}
function sqOk(sq){return typeof sq==="string"&&/^[1-9][a-i]$/.test(sq);}
function moveSquares(usi){
 if(typeof usi!=="string")return {};
 if(usi.indexOf("*")>=0)return {to:sqIndex(usi.slice(-2))};
 const body=usi.endsWith("+")?usi.slice(0,-1):usi;
 if(body.length<4)return {};
 return {from:sqIndex(body.slice(0,2)),to:sqIndex(body.slice(2,4))};
}
function pieceBaseAt(board,index){
 if(!board||typeof index!=="number")return "駒";
 const code=board.slice(2*index,2*index+2);
 if(code.length<2||code==="..")return "駒";
 return PIECE[code[1].toUpperCase()]||"駒";
}
function handHtml(hand){
 const order=["R","B","G","S","N","L","P"],parts=[];
 for(const role of order){const count=hand&&hand[role];if(typeof count==="number"&&count>0)parts.push('<span>'+PIECE[role]+(count>1?count:"")+'</span>');}
 return parts.length?parts.join(""):'<span>なし</span>';
}
function currentComment(index){
 if(!kifu||!kifu.commentary)return "";
 const keys=Object.keys(kifu.commentary).map(Number).filter(n=>n<=index).sort((a,b)=>a-b);
 return keys.length?kifu.commentary[String(keys[keys.length-1])]:"";
}
function eventText(move,viewer,board){
 if(!move)return "";
 const own=move.side===viewer,actor=own?"同志AI":"相手";
 let text="";
 if(move.captured)text=own?"同志AIが相手の"+move.captured+"を取った！":"同志AIの"+move.captured+"を取られた！";
 else{
  const squares=moveSquares(move.usi),piece=pieceBaseAt(board,squares.to);
  if(move.promote)text=actor+"が"+piece+"を成った";
  else if(move.drop)text=actor+"が"+piece+"を打った";
 }
 if(move.check)return text?text+" 王手！":(own?"同志AIが相手玉に王手をかけた！":"相手が同志AI玉に王手をかけた！");
 return text;
}
function visibleMoveWindow(index,total){
 if(!total)return [1,0];
 if(index===0)return [1,Math.min(total,MAX_VISIBLE_MOVES)];
 const from=Math.max(1,Math.min(index-Math.floor(MAX_VISIBLE_MOVES/2),total-MAX_VISIBLE_MOVES+1));
 return [from,Math.min(total,from+MAX_VISIBLE_MOVES-1)];
}
function renderKifu(show){
 if(!kifu){document.getElementById("kifu").innerHTML="";return;}
 const index=show.index|0,moves=kifu.moves||[];
 const move=index>0?moves[index-1]:null;
 const viewer=show.color==="gote"?"gote":"sente";
 const board=move&&move.board?move.board:(index===0&&kifu.initial_board?kifu.initial_board:null);
 const comment=currentComment(index),r=show.result||{};
 const foul=show.active_foul&&typeof show.active_foul==="object"?show.active_foul:null;
 const ending=show.ending&&show.ending.active?show.ending:null;
 const key=JSON.stringify([kifuLease,index,moves.length,viewer,show.done,comment,show.opponent,r.outcome,r.reason,r.moveNumber,move&&move.usi,foul&&[foul.moveNumber,foul.usi,foul.side],ending&&[ending.active,ending.reason]]);
 if(key===lastKifuKey)return;
 lastKifuKey=key;
 const squares=foul?{
  from:sqOk(foul.from_sq)?sqIndex(foul.from_sq):undefined,
  to:sqOk(foul.to_sq)?sqIndex(foul.to_sq):undefined,
 }:(move?moveSquares(move.usi):{});
 const ownerPrefix=foul?"hl-foul":(move&&move.side===viewer?"hl-own":"hl-opp");
 const kingIndex=ending&&sqOk(ending.king_sq)?sqIndex(ending.king_sq):undefined;
 const attackerIndex=ending&&sqOk(ending.attacker_sq)?sqIndex(ending.attacker_sq):undefined;
 let cells="";
 if(board){
  for(let pos=0;pos<81;pos++){
   const i=viewer==="gote"?80-pos:pos;
   let cls="";
   if(i===squares.to)cls=ownerPrefix+"-to";
   else if(i===squares.from)cls=ownerPrefix+"-from";
   if(!foul&&i===squares.to){
    if(move.captured)cls+=(cls?" ":"")+"cap";
    if(move.promote)cls+=(cls?" ":"")+"promoted";
    if(move.drop)cls+=(cls?" ":"")+"dropped";
   }
   if(i===kingIndex)cls+=(cls?" ":"")+"end-king";
   if(i===attackerIndex)cls+=(cls?" ":"")+"end-attacker";
   cells+=square(board.slice(2*i,2*i+2),viewer,cls);
  }
 }
 const moveWindow=visibleMoveWindow(index,moves.length),from=moveWindow[0],to=moveWindow[1];
 let list="";
 for(const m of moves){
  if(m.n<from||m.n>to)continue;
  const own=m.side===viewer;
  list+='<div class="mv '+(own?"own":"opp")+(!foul&&m.n===index?" cur":"")+'"><span class="who">'+(own?"同志":"相手")+'</span>'+m.n+"."+esc(m.notation)+"</div>";
 }
 const head='<div class="head"><b>AI衝立将棋 感想戦</b><span>'+
  (show.opponent?("相手 "+esc(show.opponent)+" / "):"")+
  (outcomeLabel[r.outcome]||"結果未確定")+" / "+(reasonLabel[r.reason]||"理由未確定")+" / "+
  (r.moveNumber||0)+'手</span></div>';
 const st=show.status||null;
 const stat=st?Object.keys(statLabel).filter(k=>st[k])
  .map(k=>'<span><i>'+statLabel[k]+'</i>'+esc(st[k])+'</span>').join(""):"";
 const hands=move&&move.hands?move.hands:{sente:{},gote:{}};
 const opponentSide=viewer==="sente"?"gote":"sente";
 const opponentLabel=show.opponent?("相手 "+esc(show.opponent)):"相手";
 const event=foul?esc("反則: "+(foul.reason_label||"反則")):ending?esc(ending.label||"終局"):esc(eventText(move,viewer,board));
 const foulText=foul?(foul.note||((foul.reason_label?foul.reason_label+" — ":"")+(foul.commentary||""))):"";
 const notices=(foul?'<div class="notice foul"><b>反則</b>'+esc(foulText)+'</div>':"")+
  (ending?'<div class="notice end"><b>'+esc(ending.label||"終局")+'</b>'+esc(ending.text||"")+'</div>':"");
 const commentText=foul?foulText:(ending?(ending.text||""):comment);
 const top='<div class="ph top opp"><b>'+opponentLabel+'（'+(colorLabel[opponentSide]||"")+'）</b><div class="hand">'+handHtml(hands[opponentSide])+'</div></div>';
 const bottom='<div class="ph bottom own"><b>同志AI（'+(colorLabel[viewer]||"")+'）</b><div class="hand">'+handHtml(hands[viewer])+'</div><span class="event">'+event+'</span></div>';
 document.getElementById("kifu").innerHTML=head+top+
  (cells?'<div class="board">'+cells+'</div>':'<div class="board"></div>')+bottom+
  '<div class="side">'+(stat?'<div class="stat">'+stat+'</div>':'')+notices+
  '<div class="moves">'+list+'</div>'+
  '<div class="cmt"><div class="cmt-text">'+esc(commentText)+'</div></div></div>';
}
async function loadKifu(){
 if(kifuLease===null)return;
 if(kifu!==null)return;
 try{const r=await fetch("/api/tsuitate/kifu",{cache:"no-store"});
  if(r.ok){kifu=await r.json();}}catch(e){}
}
function applyReview(d){
 const show=d.review;
 if(show&&show.active){
  document.body.classList.add("reviewing");
  if(kifuLease!==d.lease_id){kifu=null;kifuLease=d.lease_id;lastKifuKey="";}
  loadKifu().then(()=>renderKifu(show));
 }else{
  document.body.classList.remove("reviewing");
  kifu=null;kifuLease=null;lastKifuKey="";
 }
}
// The spectator fields are already a projection of public, verified state.
// One loopback/control failure must not erase them for a visible frame: the
// clock is explicitly labelled as sampled at acquisition time, and the live
// board is never shown.  Keep the last verified projection only inside a
// short bound; if the control connection really is down, the view still fails
// closed instead of presenting minutes-old state as current.
let lastGoodAt=null;
function applyFailure(d){
 if(lastGoodAt===null||performance.now()-lastGoodAt>5000){
  apply(d&&d.ok===false?d:{ok:false});
  applyReview(d&&typeof d==="object"?d:{});
 }
}
async function refresh(){
 try{
  const r=await fetch("/api/tsuitate",{cache:"no-store"});
  if(!r.ok)throw new Error("unavailable");
  const d=await r.json();
  if(d.ok!==true){applyFailure(d);return;}
  // Only a payload that actually applied becomes the stale fallback.  A
  // malformed ok:true response must not hold the failure gate open for five
  // seconds merely because the server claimed success.
  apply(d);applyReview(d);
  lastGoodAt=performance.now();
 }catch(e){applyFailure(null);}
}
refresh();setInterval(refresh,1000);
</script></html>"""


def read_review(state_dir, runtime_id: str, generation: int) -> dict | None:
    """The 感想戦 payload published for this exact view runtime, or ``None``."""
    if not state_dir:
        return None
    try:
        return read_show(state_dir, runtime_id=runtime_id, generation=generation)
    except Exception:
        return None


def status_projection(runtime_id: str, generation: int, lease_id: str,
                      *, state_dir=None) -> dict:
    base = {
        "runtime_id": runtime_id,
        "generation": generation,
        "lease_id": lease_id,
    }
    show = show_view(read_review(state_dir, runtime_id, generation))
    try:
        status = call_beta_control("status")
    except ControlError as exc:
        return {**base, "ok": False, "error": exc.code}
    try:
        player_view = project_player_view(status.get("playerView"))
    except ControlError:
        player_view = None
    spectator_view = None
    if player_view is not None:
        spectator_view = {
            "yourColor": player_view["yourColor"],
            "turn": player_view["turn"],
            "moveNumber": player_view["moveNumber"],
            "clocks": player_view["clocks"],
            "status": player_view["status"],
        }
    try:
        game_result = project_game_result(status.get("gameResult"))
    except ControlError:
        game_result = None
    # A result may only appear for a match the Worker already settled, so the
    # viewer never learns the outcome of a game that is still running.
    if game_result is not None and status["state"] != "finished":
        game_result = None
    return {
        **base,
        "ok": True,
        "state": status["state"],
        "brainVersion": status.get("brainVersion"),
        "completedGames": status["completedGames"],
        "reservedGames": status["reservedGames"],
        "stopRequested": status["stopRequested"],
        "readyForNextRun": status["readyForNextRun"],
        "gameActive": status["state"] in {"playing", "draining"},
        "spectatorView": spectator_view,
        "gameResult": game_result,
        "review": show,
    }


def handler_for(runtime_id: str, generation: int, lease_id: str, *, state_dir=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path in {"/", "/broadcast"}:
                body = HTML.encode("utf-8")
                kind = "text/html; charset=utf-8"
                status = 200
            elif self.path == "/api/tsuitate":
                data = status_projection(runtime_id, generation, lease_id,
                                         state_dir=state_dir)
                body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                kind = "application/json"
                status = 200
            elif self.path == "/api/tsuitate/kifu":
                payload = read_review(state_dir, runtime_id, generation)
                if payload is None:
                    self.send_error(404)
                    return
                body = json.dumps(
                    {"moves": payload.get("moves"), "move_count": payload.get("move_count"),
                     "initial_board": payload.get("initial_board"),
                     "commentary": payload.get("commentary")},
                    ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                kind = "application/json"
                status = 200
            else:
                self.send_error(404)
                return
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_error(405)

        def log_message(self, *_args):
            pass

    return Handler


def serve(*, port: int, runtime_id: str, generation: int, lease_id: str,
          state_dir=None) -> None:
    HTTPServer(("127.0.0.1", port),
               handler_for(runtime_id, generation, lease_id,
                           state_dir=state_dir)).serve_forever()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--runtime-id", required=True)
    parser.add_argument("--generation", type=int, required=True)
    parser.add_argument("--lease-id", required=True)
    parser.add_argument("--state-dir", default=None)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535 or args.generation < 1:
        parser.error("invalid runtime arguments")
    serve(port=args.port, runtime_id=args.runtime_id, generation=args.generation,
          lease_id=args.lease_id, state_dir=args.state_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())