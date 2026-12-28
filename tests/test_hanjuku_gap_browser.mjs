import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const enabled=process.env.SOREN_OVERLAY_BROWSER_TESTS==='1';
// These DOM/CSS contracts do not use WebGL.  Some headless Linux
// environments deadlock Chromium screenshots in the software-GL path, so use
// the normal browser raster path without software GL; layout itself is unchanged.
const chromiumLaunch={headless:true,args:['--disable-gpu','--disable-software-rasterizer']};

test('the measured gap shows live toasts and the sortie chart, and clears on switch', {skip:!enabled}, async()=>{
  const {chromium}=await import('playwright');
  const now=Math.floor(Date.now()/1000);
  const owned=['アルマムーン','ヒュペルボレア','ボッサール','アイアイエー'];
  const moves=[
    '余白出撃: パプリカ / カルーン→ジュメルズ / 成立未確認 / 段階 A:001e11d9:Mdf4142',
    '余白出撃: どうし / アルマムーン→テラビル / 行軍中 / 段階 A:002 / 理由 テラビルの敵を討つ',
  ];
  const build=(clock, extraMoves=[], extraOwned=[], decision='敵の卵使用を避けるため、致死確認できる切り札を優先', step='J3')=>[
    'SOREN/CORNER: RETRO / hanjuku-hero / 進行中',
    '半熟英雄 / 最終観測・記録',
    '第5話 / 所持金 123G',
    'ゲーム内: 1年11月（最終観測）',
    '兵力: 9名 / 停滞 3秒',
    '将軍数: 12人（前月の完全名簿）',
    '戦闘結果: 4勝 / 1敗 / 未分類 0',
    '戦闘: 開始 6 / 終了 5 / 切り札確定 2',
    '失った城: ジョンリギ',
    '出撃: 成立 3 / 失敗 1',
    '画面: battle_menu / battle',
    `計画段階: ${step}（完了未確認）`,
    '保留計画: sortie',
    `投影余白: side=left x=0 w=239 until=${clock+30}`,
    `余白占領記録: ${[...owned, ...extraOwned].join(' / ')}`,
    `余白出撃意図: どうし / アルマムーン→ボス / 攻撃 / 状態 pending / 段階 ${step} / 理由 ボスの敵を討つ`,
    `余白進行: battle / 戦闘・切り札 / ${step==='J3' ? 'menu' : 'announce'} / クースカン`,
    `余白交戦HP: until=${clock+20} 敵シェーブル 55 / どうし 70`,
    `余白交戦兵数: until=${clock+20} 敵 4 / 我 7`,
    `余白戦闘計画: until=${clock+20} 攻撃 ボス / 段階 J3 / 方針 retry_with_opening_cards`,
    `余白切り札: until=${clock+20} 予定 ゼンマイン・クースカン / 使用 ゼンマイン / 現在 クースカン(menu)`,
    `余白戦闘判断: until=${clock+20} ${decision}`,
    `余白卵対策: until=${clock+20} 奥の手選択済み`,
    ...moves, ...extraMoves,
  ].join('\n');
  let text=build(now);
  let feedAt=now;
  const state=()=>({gameGapEnabled:true,updatedAt:feedAt,feeds:{showStatusG:{text,updatedAt:feedAt,lineCount:30}},notifications:{events:[],generators:[],work:{active:false}}});
  const html=fs.readFileSync(path.join(root,'overlays/direct_broadcast_overlay.html'),'utf8');
  const server=http.createServer((req,res)=>{
    if(req.url==='/__soren_overlay/broadcast/state'){res.setHeader('Content-Type','application/json');res.end(JSON.stringify(state()));return;}
    res.setHeader('Content-Type','text/html; charset=utf-8');
    if(req.url==='/game-gap'){res.end('<iframe data-soren-overlay-region="game-gap" src="/overlay" style="position:fixed;left:0;top:90px;width:960px;height:540px;border:0"></iframe>');return;}
    res.end(html.replace('<body>','<body><div style="position:absolute;left:239px;top:90px;width:721px;height:540px;background:#13223a;border:4px solid #f5df64;box-sizing:border-box"></div>'));
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin=`http://127.0.0.1:${server.address().port}`;
  const browser=await chromium.launch(chromiumLaunch);
  try{
    const page=await browser.newPage({viewport:{width:1280,height:720}});
    await page.addInitScript(stamp=>{window.gapClock=stamp;Date.now=()=>window.gapClock*1000;},now);
    await page.goto(origin+'/overlay');
    await page.waitForFunction(()=>document.getElementById('hanjuku-gap').style.display==='block');
    const read=()=>page.evaluate(()=>{
      const gap=document.getElementById('hanjuku-gap'),r=gap.getBoundingClientRect();
      const contents=gap.querySelector('.hanjuku-gap-content')?.getBoundingClientRect();
      return {box:[r.x,r.y,r.width,r.height],text:gap.textContent,
        // The fixed grid must not scale or rotate content.  Assert the
        // visible pixel bounds rather than implementation-specific scrollHeight.
        overflow:!contents||contents.bottom>r.bottom+1||contents.right>r.right+1,
        moves:[...gap.querySelectorAll('.map-route')].map(e=>e.textContent),
        minimap:Boolean(gap.querySelector('.hanjuku-gap-minimap')),
        toasts:[...gap.querySelectorAll('.hanjuku-gap-toast')].map(e=>e.textContent),
        sidebar:document.getElementById('feed-g').textContent};
    });
    let result=await read();
    assert.deepEqual(result.box,[0,90,239,540]);
    assert.equal(result.overflow,false);
    // The left is a sortie chart, not a copy of the right status card.
    assert.equal(result.moves.length,2);
    for (const part of ['出撃','成立未確認','カルーン','ジュメルズ']) assert.ok(result.moves[0].includes(part), part);
    for (const part of ['出撃','行軍中','アルマムーン','テラビル']) assert.ok(result.moves[1].includes(part), part);
    assert.equal(result.minimap,true);
    assert.ok(result.text.includes('進軍数 2'),result.text.slice(0,400));
    assert.ok(result.text.includes('進行フロー'),result.text.slice(0,400));
    assert.ok(result.text.includes('戦闘・切り札：メニュー操作中 / クースカン'),result.text.slice(0,400));
    // Live battle detail shows as one truncated line: reason first, then plan/cards/egg.
    assert.ok(result.text.includes('交戦中 計画: 攻撃 ボス'),result.text.slice(0,400));
    assert.ok(result.text.includes('判断: 敵の卵使用を避けるため'),result.text.slice(0,400));
    // Owner 2026-11-06: the minimap carries routes only; the intent
    // ('出撃予定：J3 ...') stays in the 出撃意図 line, not on the chart.
    assert.ok(!result.text.includes('出撃予定：J3'), result.text.slice(0,600));
    assert.ok(!result.text.includes('出撃（具体的な操作は未確認）'));
    assert.ok(result.text.includes('計画: 攻撃 ボス'),'plan in battle line');
    assert.ok(result.text.includes('卵対策: 奥の手選択済み'),'egg in battle line');
    for(const old of ['現在状況','戦績・戦闘','入力・観測','AI戦闘計画']){
      assert.ok(!result.text.includes(old),`left status card removed: ${old}`);
    }
    // The right status card keeps the live status.
    assert.match(result.sidebar,/兵力/);
    assert.match(result.sidebar,/将軍数/);
    // Full text stays in DOM, but the fixed-height news/progress areas may
    // crop overflow without scrolling or shrinking the sortie chart.
    const longDetail='長い進行状況もすべて表示する'.repeat(30);
    const longLine='余白進行: battle / 戦闘・切り札 / menu / '+longDetail;
    text=build(now).replace('余白進行: battle / 戦闘・切り札 / menu / クースカン',longLine);
    await page.evaluate(payload=>window.__sorenBroadcastState=payload,
      {...state(),feeds:{showStatusG:{text,updatedAt:feedAt,lineCount:30}}});
    await page.waitForTimeout(1100);
    const wrapped=await page.evaluate(()=>{
      const gap=document.getElementById('hanjuku-gap');
      const column=gap.querySelector('.hanjuku-gap-content');
      const item=column.querySelector('.hanjuku-gap-progress-item');
      const progress=item.closest('.hanjuku-gap-progress');
      const style=getComputedStyle(item);
      const bounds=gap.getBoundingClientRect();
      const fitted=column.getBoundingClientRect();
      return {text:item.textContent, overflowStyle:getComputedStyle(progress).overflowY,
        whiteSpace:style.whiteSpace, textOverflow:style.textOverflow,
        lineCount:item.scrollHeight/parseFloat(style.lineHeight),
        scale:new DOMMatrixReadOnly(getComputedStyle(column).transform).a,
        nestedScroll:progress.scrollHeight>progress.clientHeight,
        clipped:fitted.bottom>bounds.bottom+1||fitted.right>bounds.right+1};
    });
    assert.ok(wrapped.text.includes(longDetail),'long flow detail must survive parsing');
    assert.notEqual(wrapped.textOverflow,'ellipsis','news entry must never show dots');
    assert.notEqual(wrapped.whiteSpace,'nowrap','long news entry must wrap');
    assert.ok(wrapped.lineCount>1,'long news entry must occupy multiple lines');
    assert.notEqual(wrapped.overflowStyle,'auto','no inner scrollbar is allowed');
    assert.equal(wrapped.nestedScroll,true,'excessively long progress may be clipped');
    assert.equal(wrapped.scale,1,'long news must not shrink the chart');
    assert.equal(wrapped.clipped,false,'the column must stay inside the measured gap');
    // The news strip shows only the latest four distinct observations; no
    // page rotation and no ellipsis. Repeated polls must not duplicate entries.
    const longReason='敵の卵を避けつつ攻撃する根拠'.repeat(20);
    const decisions=[
      {id:'g1-abcdef12:1:10',at:now,screen:'month_menu',actions:['down','a'],
        reasons:['month_plan / 理由 兵士が不足しているため補充を選ぶ']},
      {id:'g1-abcdef12:1:11',at:now,screen:'general_list',actions:['r','down'],
        reasons:['general_page / 理由 未確認の将軍がいるのでページを送る']},
      {id:'g1-abcdef12:1:12',at:now,screen:'battle_menu',actions:['a'],
        reasons:['battle_card / 理由 '+longReason]},
      {id:'g1-abcdef12:1:13',at:now,screen:'world_map',actions:['select'],reasons:[]},
    ];
    text=build(now)+'\n'+decisions.map(r=>'余白判断: '+JSON.stringify(r)).join('\n');
    await page.evaluate(payload=>window.__sorenBroadcastState=payload,state());
    await page.waitForTimeout(1150);
    let audit=await page.evaluate(()=>[...document.querySelectorAll('.hanjuku-gap-decision')]
      .map(e=>({text:e.textContent,whiteSpace:getComputedStyle(e).whiteSpace,
        textOverflow:getComputedStyle(e).textOverflow})));
    assert.equal(audit.length,4,'every decision and page press must appear');
    assert.ok(audit.some(d=>d.text.includes('月')||d.text.includes('month_plan')));
    assert.ok(audit.some(d=>d.text.includes('R → ↓') && d.text.includes('ページを送る')));
    assert.ok(audit.some(d=>d.text.includes(longReason)));
    // Owner 2026-11-06: a decision without a reason shows only the operation.
    assert.ok(audit.every(d=>!d.text.includes('個別の判断理由は記録されていません')));
    assert.ok(audit.every(d=>!d.text.includes('観測 {')));
    assert.ok(audit.every(d=>d.whiteSpace!=='nowrap' && d.textOverflow!=='ellipsis'));
    const decisionFit=await page.evaluate(()=>{
      const gap=document.getElementById('hanjuku-gap');
      const col=gap.querySelector('.hanjuku-gap-content');
      const news=gap.querySelector('.hanjuku-gap-news');
      const box=gap.getBoundingClientRect(), fitted=col.getBoundingClientRect();
      return {scroll:getComputedStyle(news).overflowY, height:news.getBoundingClientRect().height,
        clipped:fitted.bottom>box.bottom+1 || fitted.right>box.right+1,
        retained:news.querySelectorAll('.hanjuku-gap-decision').length};
    });
    assert.equal(decisionFit.scroll,'hidden','news overflow must be clipped, not scrolled');
    assert.equal(decisionFit.height,210,'the news strip height must be fixed');
    assert.equal(decisionFit.clipped,false,'news and chart must stay in the overlay');
    assert.equal(decisionFit.retained,4,'only the latest four decisions are retained');
    await page.waitForTimeout(1100);
    assert.equal(await page.locator('.hanjuku-gap-decision').count(),4,
      'polling the same feed must not duplicate decisions');

    // Regression: a 48-entry backlog stays at normal scale and retains only
    // the newest four DOM rows, with no automatic history rotation.
    const backlog=Array.from({length:48},(_,i)=>({
      id:`g1-abcdef12:1:${100+i}`,at:now,screen:'month_menu',
      actions:['down','a'],reasons:['判断根拠と画面操作を記録する'.repeat(14)],
    }));
    text=build(now)+'\n'+[...decisions,...backlog]
      .map(d=>'余白判断: '+JSON.stringify(d)).join('\n');
    await page.evaluate(payload=>window.__sorenBroadcastState=payload,state());
    await page.waitForTimeout(1150);
    const crowded=await page.evaluate(()=>{
      const surface=document.getElementById('hanjuku-gap');
      const content=surface.querySelector('.hanjuku-gap-content');
      const news=surface.querySelector('.hanjuku-gap-news');
      const chart=surface.querySelector('.hanjuku-gap-flow');
      return {ids:[...surface.querySelectorAll('.hanjuku-gap-decision')].map(e=>e.dataset.decisionId),
        scale:new DOMMatrixReadOnly(getComputedStyle(content).transform).a,
        height:news.getBoundingClientRect().height,
        overflow:getComputedStyle(news).overflowY,
        chartVisible:chart.getBoundingClientRect().height>0,
        hasPagination:Boolean(surface.querySelector('.hanjuku-gap-page-info'))};
    });
    assert.deepEqual(crowded.ids,backlog.slice(-4).reverse().map(e=>e.id),
      'only newest decisions appear in descending order');
    assert.equal(crowded.height,210,'news must keep its fixed height even with a backlog');
    assert.equal(crowded.overflow,'hidden');
    assert.equal(crowded.scale,1,'the whole overlay must not shrink');
    assert.equal(crowded.chartVisible,true,'the sortie chart keeps its own region');
    assert.equal(crowded.hasPagination,false,'history pagination was removed');
    await page.evaluate(()=>window.gapClock+=7);
    await page.waitForTimeout(1100);
    const afterWait=await page.evaluate(()=>[...document.querySelectorAll('.hanjuku-gap-decision')]
      .map(e=>e.dataset.decisionId));
    assert.deepEqual(afterWait,crowded.ids,'history must not rotate after 6.5 seconds');
    await page.evaluate(stamp=>window.gapClock=stamp,now);

    // A new sortie and a captured castle become toasts on the next observation.
    const clock=now+2; feedAt=clock;
    text=build(clock,['余白出撃: キッシュ / バスカビル→プトレマイス / 行軍中 / 段階 B:003'],['ジュメルズ'],
      '防御を固めるため切り札を温存','J4');
    await page.evaluate(stamp=>window.gapClock=stamp,clock);
    await page.evaluate(payload=>window.__sorenBroadcastState=payload,{...state(),feeds:{showStatusG:{text,updatedAt:clock,lineCount:30}}});
    await page.waitForTimeout(1200);
    result=await read();
    assert.equal(result.overflow,false);
    assert.equal(result.moves.length,3);
    assert.ok(result.toasts.some(t=>t.includes('出撃 キッシュ')),result.toasts.join('|'));
    assert.ok(result.toasts.some(t=>t.includes('城を奪取 ジュメルズ')),result.toasts.join('|'));
    assert.ok(result.toasts.some(t=>t.includes('進行 戦闘・切り札：効果の表示を確認')),
      'a recorded stage change must enter the 速報 timeline: '+result.toasts.join('|'));
    assert.ok(result.text.includes('戦闘・切り札：効果の表示を確認 / クースカン'));
    // Owner 2026-11-06: the intent is shown once in the 出撃意図 line; the
    // chart no longer repeats it as a live block or as a plan toast.
    assert.ok(!result.toasts.some(t=>t.includes('出撃予定')),
      'the intent must not reappear as a chart toast: '+result.toasts.join('|'));
    // A changed battle decision reason updates the battle line.
    assert.ok(result.text.includes('判断: 防御を固めるため切り札を温存'),result.text.slice(0,400));
    // No redundant 速報 heading on the card.
    assert.ok(!result.text.includes('速報'));
    // A poll without changes must not recreate the toast DOM (flicker guard).
    await page.evaluate(()=>{const t=document.querySelector('#hanjuku-gap .hanjuku-gap-toast'); if(t) t.dataset.probe='kept';});
    await page.waitForTimeout(1200);
    assert.equal(await page.evaluate(()=>document.querySelector('#hanjuku-gap .hanjuku-gap-toast')?.dataset.probe||null),'kept');
    if(process.env.SOREN_OVERLAY_ARTIFACT_DIR){fs.mkdirSync(process.env.SOREN_OVERLAY_ARTIFACT_DIR,{recursive:true});await page.screenshot({path:path.join(process.env.SOREN_OVERLAY_ARTIFACT_DIR,'hanjuku-gap.png')});}
    // A row may disappear because its tracking receipt was discarded, not
    // because the game proved that the general arrived, died or returned.
    feedAt=now+5;
    text=build(feedAt, [], [], '到着を未確認', 'J4');
    await page.evaluate(stamp=>window.gapClock=stamp,feedAt);
    await page.evaluate(payload=>window.__sorenBroadcastState=payload,state());
    await page.waitForTimeout(1200);
    result=await read();
    assert.ok(result.toasts.some(t=>t.includes('追跡記録が消失')),
      'lost chart receipts must be reported as unconfirmed: '+result.toasts.join('|'));
    assert.ok(!result.toasts.some(t=>t.includes('の行軍が終了')),
      'disappearance alone must never announce an observed march end');

    // A stage ID (or the inferred sortie pending category) alone never
    // claims that an order was actually issued.
    const setPlanState=async (stamp, phase, step='J7')=>{
      feedAt=stamp;
      text=build(stamp, [], [], '敵の卵を避ける', step);
      if(phase==='missing'){
        text=text.split('\n').filter(line=>!line.startsWith('余白出撃意図: ')
          && !line.startsWith('余白戦闘計画: ')).join('\n');
      }else if(phase==='mismatch'){
        text=text.replace(`段階 ${step} / 理由 ボスの敵を討つ`,
                          '段階 J70 / 理由 ボスの敵を討つ');
      }else{
        text=text.replace('状態 pending', `状態 ${phase}`);
      }
      await page.evaluate(s=>window.gapClock=s,stamp);
      await page.evaluate(payload=>window.__sorenBroadcastState=payload,state());
      await page.waitForTimeout(1200);
      return read();
    };
    // Owner 2026-11-06: the sortie intent is shown once in the 出撃意図 line;
    // the chart must not repeat it in any state (planned, mismatch, issued).
    result=await setPlanState(now+100,'missing');
    assert.ok(!result.text.includes('計画確認中'), result.text.slice(0,500));
    assert.ok(!result.text.includes('行動内容未取得'),result.text.slice(0,500));
    assert.ok(!result.text.includes('処理中 出撃'));
    result=await setPlanState(now+102,'mismatch');
    assert.ok(!result.text.includes('計画確認中'), 'the chart must not mirror the intent');
    result=await setPlanState(now+104,'launched');
    assert.ok(!result.text.includes('出撃命令済み'), 'the intent stays in the 出撃意図 line');
    result=await setPlanState(now+106,'launched_unconfirmed');
    assert.ok(!result.text.includes('出撃命令済み'));
    // Exact deadline, even if the status feed mtime does not change.
    await page.evaluate(()=>window.gapClock+=31);
    await page.waitForTimeout(1100);
    assert.equal(await page.locator('#hanjuku-gap').isVisible(),false);
    // A game switch clears the surface and its toasts.
    text='SOREN/CORNER: RETRO / another-game / 進行中'; feedAt=now;
    await page.evaluate(stamp=>window.gapClock=stamp,now);
    await page.waitForTimeout(1100);
    assert.equal(await page.locator('#hanjuku-gap').isVisible(),false);
    // Dedicated iframe crop starts at y=0 locally, while the host owns y=90.
    await page.goto(origin+'/game-gap');
    const frame=page.frames().find(f=>f.url().endsWith('/overlay'));
    await frame.waitForFunction(()=>window.__sorenBroadcastOverlayHealth?.updatedAt>0);
    assert.equal(await frame.locator('#broadcast-sidebar').isVisible(),false);
  }finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
});
