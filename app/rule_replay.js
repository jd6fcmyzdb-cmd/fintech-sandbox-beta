/* Historical notification replay and actual recorded events. No trades are created here. */
(function(root){
  'use strict';
  function eventIndex(points,event){
    let index=points.findIndex(p=>p.day>=event.day);
    if(index<0)index=points.length-1;
    return Math.max(0,index);
  }
  function clusters(points,events,width){
    const bins=Math.max(2,Math.floor((width-60)/86)),groups=new Map();
    for(const event of events){
      const index=eventIndex(points,event),bucket=Math.min(bins-1,Math.floor(index/Math.max(1,points.length)*bins));
      const side=event.kind.endsWith('buy')?'buy':'sell',key=bucket+'-'+side;
      if(!groups.has(key))groups.set(key,{bucket,side,index,events:[]});groups.get(key).events.push({...event,index});
    }
    return [...groups.values()];
  }
  function createMusic(){
    let context=null,source=null,enabled=false,version=0;
    function stop(){version++;if(source){source.stop();source.disconnect();source=null;}}
    async function start(){
      if(!enabled||source)return false;
      const Audio=globalThis.AudioContext||globalThis.webkitAudioContext;if(!Audio)return false;
      const audio=context ||= new Audio(),ticket=version;await audio.resume();if(!enabled||ticket!==version||context!==audio||audio.state!=='running')return false;
      const beat=.24,notes=[60,64,67,72,67,64,62,67,59,62,67,71,67,62,64,67],length=notes.length*beat;
      const buffer=audio.createBuffer(1,Math.ceil(audio.sampleRate*length),audio.sampleRate),samples=buffer.getChannelData(0);
      for(let i=0;i<samples.length;i++){
        const t=i/audio.sampleRate,n=Math.floor(t/beat),phase=t%beat,f=440*2**((notes[n%notes.length]-69)/12),envelope=Math.min(1,phase/.015)*Math.max(0,1-phase/(beat*.9));
        samples[i]=.035*envelope*(Math.sin(2*Math.PI*f*phase)+.18*Math.sin(4*Math.PI*f*phase));
      }
      if(!enabled||source||ticket!==version||context!==audio)return false;source=audio.createBufferSource();source.buffer=buffer;source.loop=true;source.connect(audio.destination);source.start();return true;
    }
    async function prepare(){const Audio=globalThis.AudioContext||globalThis.webkitAudioContext;if(!Audio)return false;const audio=context ||= new Audio();await audio.resume();return context===audio&&audio.state==='running';}
    return {start,stop,prepare,isPlaying:()=>Boolean(source),setEnabled(value){enabled=value;if(!value)stop();},dispose(){enabled=false;stop();if(context){void context.close();context=null;}}};
  }
  function crossedEvents(points,events,through,seen){return events.filter(e=>eventIndex(points,e)<=through&&!seen.has(e.id));}
  function comparisonAt(data,index){const p=data.points[index];if(!p?.account||!p.buy_hold)return null;return {strategy:Number(p.account.return_pct),hold:Number(p.buy_hold.return_pct),difference:Number(p.account.return_pct)-Number(p.buy_hold.return_pct),drawdown:Number(p.buy_hold.max_drawdown_pct)};}
  function takeaway(data,index){
    const events=data.events.filter(e=>eventIndex(data.points,e)<=index),buy=events.filter(e=>e.kind==='signal_buy').length,sell=events.filter(e=>e.kind==='signal_sell').length,comparison=comparisonAt(data,index);
    const lines=[`여기까지 매수 조건 ${buy}번 · 매도 조건 ${sell}번을 확인했어요.`];
    if(comparison&&Number.isFinite(comparison.difference))lines.push(`같은 기간 그냥 보유했을 때보다 ${Math.abs(comparison.difference).toFixed(2)}%p ${comparison.difference>0?'높았어요':comparison.difference<0?'낮았어요':'같았어요'}.`);
    else lines.push('매수·매도 조건과 가상 거래가 함께 있어야 수익률을 비교할 수 있어요.');
    lines.push(data.mode==='records'?'저장된 실제 신호·가상 거래 기록이에요. 실제 주식 주문을 뜻하지 않아요.':'과거 가격으로 시험한 결과이며 앞으로의 수익을 보장하지 않아요.');return lines;
  }
  function mount(fetchData,generation,onComplete){
    const el=id=>document.getElementById(id),dialog=el('rule-replay-dialog'),chart=el('replay-chart'),list=el('replay-events');
    let token=0,data=null,request=null,frame=0,position=0,playing=false,last=0,delay=0,selected=null,sound=false;
    let demoHooks=null,demoSeen=new Set(),completionNotified=false;
    const music=createMusic();
    const amount=value=>Number(value).toLocaleString('ko-KR',{maximumFractionDigits:data?.currency==='KRW'?0:2})+' '+(data?.currency||'');
    function eventDetail(event){return event.account?' · '+event.account.action+' · 총자산 '+amount(event.account.equity):'';}
    function updateSound(){el('replay-sound').setAttribute('aria-pressed',String(sound));el('replay-sound').textContent=sound?'♪ BGM 끄기':'♪ BGM 켜기';el('replay-sound').dataset.playing=String(sound&&playing&&music.isPlaying());}
    const svgNode=(tag,attrs={},text)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,String(v));if(text!==undefined)n.textContent=text;return n;};
    function stop(){cancelAnimationFrame(frame);frame=0;playing=false;music.stop();updateSound();el('replay-toggle').textContent=data&&position>=data.points.length-1?'처음부터 재생':'계속 재생';}
    function close(keepAudio=false){el('presentation-report').hidden=true;demoHooks=null;demoSeen=new Set();token++;stop();sound=false;if(!keepAudio)music.dispose();updateSound();el('replay-assets').hidden=true;el('replay-equity').textContent='';el('replay-initial').textContent='';el('replay-return').textContent='';el('replay-account-detail').textContent='';if(el('replay-mode-callout')){el('replay-mode-callout').hidden=true;el('replay-mode-callout').textContent='';}data=null;chart.replaceChildren();list.replaceChildren();el('replay-detail').textContent='';el('replay-status').textContent='';el('replay-position').textContent='';el('replay-note').textContent='';el('replay-title').textContent='알림 차트';if(dialog.open)dialog.close();}
    function showEvent(event){
      selected=event.id;el('replay-detail').textContent=event.day+' · '+event.label+(event.price?' · '+Number(event.price).toLocaleString('ko-KR')+' '+data.currency:'')+' · '+event.summary+eventDetail(event)+
        (event.observed?' · 관측 '+new Date(event.observed*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' KST':'');
      if(data.mode==='history'){position=eventIndex(data.points,event);stop();render();}
    }
    function renderList(){
      list.replaceChildren();
      for(const event of data.events){
        const li=document.createElement('li'),button=document.createElement('button');button.type='button';button.className='replay-event '+(event.kind.endsWith('buy')?'buy':'sell');
        button.textContent=event.day+' · '+event.label+eventDetail(event);button.onclick=()=>showEvent(event);li.append(button);list.append(li);
      }
    }
    function render(){
      if(!data?.points.length)return;
      const points=data.points,through=Math.max(0,Math.min(points.length-1,Math.floor(position))),width=Math.max(280,chart.clientWidth||700),height=430;
      const left=45,right=width-22,top=142,bottom=306,prices=points.map(p=>Number(p.price));
      const actualPrices=data.events.map(e=>Number(e.price)).filter(p=>p>0&&Number.isFinite(p)),min=Math.min(...prices,...actualPrices),max=Math.max(...prices,...actualPrices),pad=(max-min)*.12||max*.02||1;
      const x=i=>left+i/Math.max(1,points.length-1)*(right-left),y=p=>bottom-(p-min+pad)/(max-min+2*pad)*(bottom-top);
      chart.replaceChildren();const svg=svgNode('svg',{viewBox:'0 0 '+width+' '+height,role:'img','aria-label':data.name+' 가격 차트와 신호 위치'});chart.append(svg);
      for(let i=0;i<3;i++){const price=min+(max-min)*i/2,py=y(price);svg.append(svgNode('line',{x1:left,y1:py,x2:right,y2:py,stroke:'#e1e7f0'}),svgNode('text',{x:3,y:py+4,fill:'#51617b','font-size':10},price.toLocaleString('ko-KR',{maximumFractionDigits:1})));}
      for(let i=0;i<points.length;i+=Math.max(1,Math.floor(points.length/38))){if(i>through)svg.append(svgNode('rect',{x:x(i)-2,y:y(prices[i])-2,width:4,height:4,fill:'#d7bb69',opacity:.6,'shape-rendering':'crispEdges'}));}
      const visible=points.slice(0,through+1);svg.append(svgNode('polyline',{points:visible.map((p,i)=>x(i)+','+y(Number(p.price))).join(' '),fill:'none',stroke:'#4259d4','stroke-width':3,'stroke-linejoin':'round','stroke-linecap':'round'}));
      let shown=0;
      const groups=clusters(points,data.events,width);
      for(const group of groups){
        const events=group.events.filter(e=>e.index<=through);if(!events.length)continue;shown+=events.length;
        const first=events[0],ix=x(first.index),price=Number(first.price)||prices[first.index],iy=y(price),buy=group.side==='buy',color=buy?'#087d64':'#c23f58';
        const bubbleW=78,bx=Math.max(4,Math.min(width-bubbleW-4,ix-bubbleW/2)),by=buy?46+(group.bucket%2)*34:344+(group.bucket%2)*34;
        const g=svgNode('g',{tabindex:0,role:'button','aria-label':events.map(e=>e.day+' '+e.label).join(', '),style:'cursor:pointer'});
        g.append(svgNode('line',{x1:ix,y1:buy?by+26:by,x2:ix,y2:iy,stroke:color,'stroke-dasharray':'3 3',opacity:.55}),svgNode('circle',{cx:ix,cy:iy,r:4,fill:color}),svgNode('rect',{x:bx,y:by,width:bubbleW,height:26,rx:8,fill:buy?'#e4f5ee':'#fff0f3',stroke:color}),svgNode('text',{x:bx+bubbleW/2,y:by+17,'text-anchor':'middle','font-size':11,'font-weight':800,fill:color},(buy?'매수':'매도')+(events.length>1?' '+events.length+'건':' '+first.day.slice(5))));
        g.onclick=()=>{showEvent(first);if(events.length>1)el('replay-detail').textContent=events.map(e=>e.day+' '+e.label+' · '+e.summary+eventDetail(e)).join(' / ');};
        g.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();g.onclick();}};svg.append(g);
      }
      const actorX=x(through),actorY=y(prices[through]),mouth=playing&&Math.floor(position*2)%2===0?3:7;
      const actor=svgNode('g',{'aria-label':data.mode==='records'?'마지막 저장 가격 위치':'재생 위치'});
      const cell=2.5;actor.setAttribute('shape-rendering','crispEdges');
      for(let py=0;py<13;py++)for(let px=0;px<13;px++){
        const dx=px-6,dy=py-6,r=Math.hypot(dx,dy);if(r>6.3||dx>1&&Math.abs(dy)<dx*(mouth===3?.35:.8))continue;
        let fill=r>5.4?'#c88912':py<4?'#ffe979':'#ffcc35';if(px===7&&py===3)fill='#26314c';if(px===3&&py===8)fill='#f2917e';if(px===4&&py===2)fill='#fff5be';
        actor.append(svgNode('rect',{x:actorX+(px-6.5)*cell,y:actorY+(py-6.5)*cell,width:cell+.05,height:cell+.05,fill}));
      }svg.append(actor);
      svg.append(svgNode('text',{x:left,y:height-6,fill:'#465a76','font-size':11},points[0].day),svgNode('text',{x:right,y:height-6,'text-anchor':'end',fill:'#465a76','font-size':11},points[points.length-1].day));
      const account=points[through].account,comparison=comparisonAt(data,through),comparisonPanel=el('replay-benchmark');
      if(el('replay-takeaway'))el('replay-takeaway').textContent=takeaway(data,through).join(' ');
      if(comparisonPanel){
        comparisonPanel.hidden=!comparison;
        if(comparison){
          el('replay-hold-return').textContent=(comparison.hold>=0?'+':'')+comparison.hold.toFixed(2)+'%';
          el('replay-excess').textContent=(comparison.difference>=0?'+':'')+comparison.difference.toFixed(2)+'%p';
          el('replay-hold-drawdown').textContent=comparison.drawdown.toFixed(2)+'%';
          el('replay-comparison-period').textContent=points[0].day+' ~ '+points[through].day+' · 같은 시작금 · 첫 관측일 종가에 전량 매수한 경우';
          const equityChart=el('replay-equity-chart');equityChart.replaceChildren();
          const history=points.slice(0,through+1),values=history.flatMap(p=>[Number(p.account.return_pct),Number(p.buy_hold.return_pct)]),lo=Math.min(0,...values),hi=Math.max(1,...values),span=hi-lo||1;
          const equitySvg=svgNode('svg',{viewBox:'0 0 600 150',role:'img','aria-label':'동일 기간 내 룰과 단순 보유의 누적 가격 수익률 비교'});
          for(const [field,color] of [['account','#4259d4'],['buy_hold','#697586']])equitySvg.append(svgNode('polyline',{points:history.map((p,i)=>(28+i/Math.max(1,points.length-1)*550)+','+(125-(Number(p[field].return_pct)-lo)/span*105)).join(' '),fill:'none',stroke:color,'stroke-width':2.5}));
          equitySvg.append(svgNode('text',{x:6,y:14,fill:'#52627a','font-size':11},hi.toFixed(1)+'%'),svgNode('text',{x:6,y:145,fill:'#52627a','font-size':11},lo.toFixed(1)+'%'));equityChart.append(equitySvg);
        }
      }
      el('replay-assets').hidden=!data.simulation;
      if(account&&data.simulation){
        el('replay-initial').textContent=amount(data.simulation.initial);el('replay-equity').textContent=amount(account.equity);
        const pct=Number(account.return_pct);el('replay-return').textContent=(pct>=0?'+':'')+pct.toFixed(2)+'%';el('replay-return').classList.toggle('negative',pct<0);
        el('replay-account-detail').textContent='현금 '+amount(account.cash)+' · 가상 보유 '+Number(account.quantity).toLocaleString('ko-KR',{maximumFractionDigits:4})+'주 · 거래 '+account.trades+'회 · 완료 매매 '+(account.completed_cycles||0)+'회 · 최대 낙폭 '+Number(account.max_drawdown_pct||0).toFixed(2)+'% · 매수 '+data.simulation.buy_parts+'분할 / 매도 '+data.simulation.sell_parts+'분할'+(account.action?' · '+account.action:'');
      }
      el('arcade-score').textContent='SIGNALS '+shown+' / '+data.events.length;
      el('replay-position').textContent=points[through].day+' · '+Number(points[through].price).toLocaleString('ko-KR')+' '+data.currency+' · 신호·거래 '+shown+' / '+data.events.length+'건';
      el('replay-progress').value=String(through);el('replay-toggle').textContent=playing?'일시 정지':through>=points.length-1?'처음부터 재생':'계속 재생';
      [...list.children].forEach((li,i)=>{li.classList.toggle('pending',eventIndex(points,data.events[i])>through);li.classList.toggle('selected',data.events[i].id===selected);});
      el('replay-complete').hidden=through<points.length-1;if(through>=points.length-1){el('replay-complete').textContent=data.mode==='records'?'✓ 실제 기록 표시 완료':data.simulation?'✓ 시뮬레이션 완료 · 최종 자산 '+amount(account?.equity||data.simulation.initial)+' · '+Number(account?.return_pct||0).toFixed(2)+'%':'✓ 알림 시뮬레이션 완료 · 신호 '+data.events.length+'건';}
    }
    function notifyDemo(){
      if(!data)return;
      const fresh=crossedEvents(data.points,data.events,Math.floor(position),demoSeen);
      fresh.forEach(e=>demoSeen.add(e.id));if(fresh.length){const event=fresh.at(-1);el('arcade-toast').textContent='✦ '+event.day+' · '+event.label+(data.presentation?' · 테스트 푸시 확인 중':'');demoHooks?.onEvents?.(fresh);}
    }
    function completeDemo(){notifyDemo();demoHooks?.onComplete?.();if(!completionNotified&&data?.mode==='history'&&!data.draft&&data.strategy_id){completionNotified=true;onComplete?.(data);}}
    function tick(time){
      if(!playing||!data)return;
      if(last&&time-last<60){frame=requestAnimationFrame(tick);return;}
      const elapsed=last?Math.min(time-last,150):0;last=time;
      if(delay>0)delay-=elapsed;
      else{
        const previous=Math.floor(position);position=Math.min(data.points.length-1,position+elapsed/(request.settings?.duration||12000)*Math.max(1,data.points.length-1));
        if(data.events.some(e=>eventIndex(data.points,e)>previous&&eventIndex(data.points,e)<=Math.floor(position)))delay=450;
      }
      render();notifyDemo();if(position>=data.points.length-1){completeDemo();stop();return;}frame=requestAnimationFrame(tick);
    }
    function play(){
      if(!data?.points.length)return;if(position>=data.points.length-1)position=0;
      playing=true;last=0;delay=0;updateSound();if(sound)void music.start().then(updateSound).catch(()=>{});el('replay-complete').hidden=true;frame=requestAnimationFrame(tick);
    }
    async function load(){
      const seq=++token,account=generation();stop();completionNotified=false;data=null;position=0;selected=null;el('replay-assets').hidden=true;if(el('replay-benchmark'))el('replay-benchmark').hidden=true;chart.hidden=true;chart.replaceChildren();list.replaceChildren();
      el('arcade-toast').textContent='START! 내 룰을 따라 출발해요.';el('replay-status').textContent='등록한 룰로 실제 저장 일봉을 확인하고 있어요…';el('replay-position').textContent='';el('replay-detail').textContent='';el('replay-complete').hidden=true;el('replay-toolbar').hidden=true;el('replay-retry').hidden=true;
      try{
        const result=request.demo||await fetchData(request);if(seq!==token||account!==generation()||!dialog.open)return;
        data=result;el('replay-edit-return').hidden=!result.draft;el('replay-enable-alerts').hidden=!result.draft;el('replay-stock').replaceChildren(...(result.symbols || [{symbol:result.symbol,name:result.name}]).map(stock=>new Option(stock.name,stock.symbol)));el('replay-stock').value=result.symbol;el('replay-stock').disabled=Boolean(result.presentation||result.preview_only);el('replay-title').textContent=result.name+' · '+(result.mode==='records'?'실제 운용 기록':'과거 1년 알림 미리 보기');
        el('replay-status').textContent=result.points.length?result.start+' ~ '+result.end+' · 저장된 '+result.points.length+'거래일'+(result.mode==='history'?' · 일봉 종가 기준':'')+(result.partial?' · 1년 전체 데이터가 없어 확인 가능한 기간만 표시해요.':'')+(result.warmup_missing?' · '+result.warmup_missing+'일은 지표 계산에 필요한 데이터가 부족해요.':''):'저장된 최근 1년 일봉이 아직 없어요. 룰 등록은 완료됐으며 서버가 일봉을 준비한 뒤 다시 볼 수 있어요.';
        if(el('replay-mode-callout')){
          const callout=el('replay-mode-callout');callout.hidden=false;callout.dataset.mode=result.mode;
          callout.textContent=result.mode==='records'
            ?'실제 저장 기록 · 룰 등록 이후 서버가 실제로 확인해 저장한 신호·가상 매매입니다. 실제 주식 주문을 뜻하지 않아요.'
            :'과거 일봉 시뮬레이션 · 저장된 과거 종가 기준의 가정 테스트예요(비용 0, 실제 알림·매매 기록 미생성). 실제 알림은 룰 등록 이후 새로 들어오는 시세부터 발송되며, 장중 체결·지연에 따라 결과가 다를 수 있어요.';
        }
        el('replay-note').textContent=result.mode==='records'?'실제 저장된 신호·가상 거래 기록입니다. 차트 선은 일봉이고 표식은 기록의 실제 가격입니다. 날짜 목록에서 관측 시각을 확인하세요. 캐릭터는 마지막 저장 일봉에 위치합니다.':'과거 일봉 종가로 다시 계산한 알림 예시입니다. 실제 장중 알림 시점·횟수와 다를 수 있어요. 가상 자산은 신호 당일 종가에 설정한 분할 횟수대로 매매한 결과이며, 소수점 매매·비용 0으로 계산해요. 각 분할 회차는 새로운 신호가 올 때 실행하고, 매수·매도 동시 신호는 거래하지 않아요. 평단가 기준은 현재 등록값을 과거 전체에 고정 적용하며 실제 주문·푸시·거래 기록을 만들지 않습니다.';
        if(result.mode==='history'&&!result.simulation)el('replay-note').textContent='한쪽 조건만 설정한 룰의 과거 알림 시점을 표시합니다. 가상 자산은 매수·매도 조건이 모두 있는 룰에서 계산해요. 실제 주문·푸시·거래 기록은 만들지 않습니다.';
        if(result.mode==='history'){const notes=[];if(result.points.length<120)notes.push('표시 기간이 짧아 결과를 일반화하기 어려워요.');if(result.simulation){const final=result.points.at(-1)?.account;if((final?.completed_cycles||0)<3)notes.push('완료한 매수→매도가 3회 미만이라 성과 판단에 부족해요.');}if(result.uses_reference_average)notes.push('주의: 현재 등록한 평단가 '+Number(result.reference_average).toLocaleString('ko-KR')+' '+result.currency+'를 과거 전체에 고정 적용했어요. 당시 실제 보유 원가를 재현한 결과가 아니에요.');el('replay-note').textContent+=' '+notes.join(' ');}
        if(result.presentation||result.preview_only){el('replay-title').textContent=result.name+' · 과거 알림 테스트';el('replay-note').textContent=result.presentation?'저장된 과거 일봉으로 등록한 룰을 재생합니다. 전체 신호 '+result.events.length+'건 중 최대 '+result.presentation.limit+'건을 실제 푸시로 전송해요. 알림에는 과거 기준 날짜를 표시하며 현재 매매 신호가 아닙니다. 네트워크와 기기 상태에 따라 도착이 늦을 수 있어요.':'화면에서 과거 알림 시점만 확인합니다. 실제 푸시는 보내지 않으며 실제 감시·매매 기록은 바뀌지 않아요.';}
        if(!result.points.length)return;
        chart.hidden=false;el('replay-toolbar').hidden=false;el('replay-progress').max=String(result.points.length-1);renderList();
        position=result.mode==='records'?result.points.length-1:0;render();
        if(request.settings?.view==='all'){position=result.points.length-1;render();completeDemo();}else if(result.mode==='history'&&request.settings?.view!=='paused'&&!matchMedia('(prefers-reduced-motion: reduce)').matches)play();
      }catch(error){if(seq===token&&account===generation()&&dialog.open){el('replay-status').textContent='차트를 불러오지 못했어요. 룰 등록과 알림 감시는 유지됩니다. '+error.message;el('replay-retry').hidden=false;}}
    }
    function open(id,symbol,mode='history'){
      close(true);sound=true;music.setEnabled(true);updateSound();void music.prepare().catch(()=>{});request={id,symbol,mode};el('replay-title').textContent=mode==='records'?'실제 운용 기록 차트':'과거 1년 알림 미리 보기';
      if(!dialog.open)dialog.showModal();el('replay-close').focus();void load();
    }
    el('replay-close').onclick=()=>close();dialog.addEventListener('cancel',event=>{event.preventDefault();close();});dialog.addEventListener('close',()=>{stop();});
    el('replay-toggle').onclick=()=>playing?stop():play();el('replay-finish').onclick=()=>{if(!data)return;stop();position=data.points.length-1;render();completeDemo();};
    el('replay-progress').oninput=()=>{if(!data)return;stop();position=Number(el('replay-progress').value);el('replay-complete').hidden=true;render();notifyDemo();};
    el('replay-sound').onclick=async()=>{
      sound=!sound;music.setEnabled(sound);updateSound();
      if(sound&&playing){try{if(!await music.start()){sound=false;music.setEnabled(false);updateSound();}else updateSound();}catch{sound=false;music.setEnabled(false);updateSound();}}
    };
    document.addEventListener('visibilitychange',()=>{if(document.hidden&&dialog.open)stop();});
    el('replay-stock').onchange=()=>{request={...request,symbol:el('replay-stock').value};void load();};
    el('replay-retry').onclick=()=>void load();
    new ResizeObserver(()=>{if(dialog.open&&data)render();}).observe(chart);
    return {open,openDemo:(result,hooks,settings={})=>{close(true);demoHooks=hooks;demoSeen=new Set();sound=true;music.setEnabled(true);void music.prepare().catch(()=>{});request={id:result.strategy_id,symbol:result.symbol,mode:'history',demo:result,settings};dialog.showModal();el('replay-close').focus();void load();},close:()=>close(),prime:()=>{void music.prepare().catch(()=>{});}};
  }
  const exported={mount,eventIndex,clusters,createMusic,crossedEvents,comparisonAt,takeaway};if(typeof module!=='undefined')module.exports=exported;else root.RuleReplay=exported;
})(typeof globalThis!=='undefined'?globalThis:this);
