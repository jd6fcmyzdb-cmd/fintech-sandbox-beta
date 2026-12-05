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
  function mount(fetchData,generation){
    const el=id=>document.getElementById(id),dialog=el('rule-replay-dialog'),chart=el('replay-chart'),list=el('replay-events');
    let token=0,data=null,request=null,frame=0,position=0,playing=false,last=0,delay=0,selected=null;
    const svgNode=(tag,attrs={},text)=>{const n=document.createElementNS('http://www.w3.org/2000/svg',tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,String(v));if(text!==undefined)n.textContent=text;return n;};
    function stop(){cancelAnimationFrame(frame);frame=0;playing=false;el('replay-toggle').textContent='계속 재생';}
    function close(){token++;stop();data=null;chart.replaceChildren();list.replaceChildren();el('replay-detail').textContent='';el('replay-status').textContent='';el('replay-position').textContent='';el('replay-note').textContent='';el('replay-title').textContent='알림 차트';if(dialog.open)dialog.close();}
    function showEvent(event){
      selected=event.id;el('replay-detail').textContent=event.day+' · '+event.label+(event.price?' · '+Number(event.price).toLocaleString('ko-KR')+' '+data.currency:'')+' · '+event.summary+
        (event.observed?' · 관측 '+new Date(event.observed*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' KST':'');
      if(data.mode==='history'&&position<eventIndex(data.points,event)){position=eventIndex(data.points,event);stop();render();}
    }
    function renderList(){
      list.replaceChildren();
      for(const event of data.events){
        const li=document.createElement('li'),button=document.createElement('button');button.type='button';button.className='replay-event '+(event.kind.endsWith('buy')?'buy':'sell');
        button.textContent=event.day+' · '+event.label;button.onclick=()=>showEvent(event);li.append(button);list.append(li);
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
      const visible=points.slice(0,through+1);svg.append(svgNode('polyline',{points:visible.map((p,i)=>x(i)+','+y(Number(p.price))).join(' '),fill:'none',stroke:'#4259d4','stroke-width':3,'stroke-linejoin':'round','stroke-linecap':'round'}));
      let shown=0;
      const groups=clusters(points,data.events,width);
      for(const group of groups){
        const events=group.events.filter(e=>e.index<=through);if(!events.length)continue;shown+=events.length;
        const first=events[0],ix=x(first.index),price=Number(first.price)||prices[first.index],iy=y(price),buy=group.side==='buy',color=buy?'#087d64':'#c23f58';
        const bubbleW=78,bx=Math.max(4,Math.min(width-bubbleW-4,ix-bubbleW/2)),by=buy?46+(group.bucket%2)*34:344+(group.bucket%2)*34;
        const g=svgNode('g',{tabindex:0,role:'button','aria-label':events.map(e=>e.day+' '+e.label).join(', '),style:'cursor:pointer'});
        g.append(svgNode('line',{x1:ix,y1:buy?by+26:by,x2:ix,y2:iy,stroke:color,'stroke-dasharray':'3 3',opacity:.55}),svgNode('circle',{cx:ix,cy:iy,r:4,fill:color}),svgNode('rect',{x:bx,y:by,width:bubbleW,height:26,rx:8,fill:buy?'#e4f5ee':'#fff0f3',stroke:color}),svgNode('text',{x:bx+bubbleW/2,y:by+17,'text-anchor':'middle','font-size':11,'font-weight':800,fill:color},(buy?'매수':'매도')+(events.length>1?' '+events.length+'건':' '+first.day.slice(5))));
        g.onclick=()=>{showEvent(first);if(events.length>1)el('replay-detail').textContent=events.map(e=>e.day+' '+e.label+' · '+e.summary).join(' / ');};
        g.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();g.onclick();}};svg.append(g);
      }
      const actorX=x(through),actorY=y(prices[through]),mouth=playing&&Math.floor(position*2)%2===0?3:7;
      const actor=svgNode('g',{'aria-label':data.mode==='records'?'마지막 저장 가격 위치':'재생 위치'});
      actor.append(svgNode('path',{d:'M '+actorX+' '+actorY+' L '+(actorX+12)+' '+(actorY-mouth)+' A 13 13 0 1 0 '+(actorX+12)+' '+(actorY+mouth)+' Z',fill:'#ffc845',stroke:'#b27a00','stroke-width':1.5}),svgNode('circle',{cx:actorX+1,cy:actorY-7,r:2,fill:'#342e22'}));svg.append(actor);
      svg.append(svgNode('text',{x:left,y:height-6,fill:'#465a76','font-size':11},points[0].day),svgNode('text',{x:right,y:height-6,'text-anchor':'end',fill:'#465a76','font-size':11},points[points.length-1].day));
      el('replay-position').textContent=points[through].day+' · '+Number(points[through].price).toLocaleString('ko-KR')+' '+data.currency+' · 신호·거래 '+shown+' / '+data.events.length+'건';
      el('replay-progress').value=String(through);el('replay-toggle').textContent=playing?'일시 정지':through>=points.length-1?'처음부터 재생':'계속 재생';
      [...list.children].forEach((li,i)=>{li.classList.toggle('pending',eventIndex(points,data.events[i])>through);li.classList.toggle('selected',data.events[i].id===selected);});
      if(through>=points.length-1){el('replay-complete').hidden=false;el('replay-complete').textContent=data.mode==='records'?'실제 기록을 모두 표시했어요. 말풍선이나 날짜를 눌러 상세 내용을 확인하세요.':'과거 1년 재생 완료 · 신호 '+data.events.length+'건. 말풍선과 날짜 목록은 그대로 남아 있어요.';}
    }
    function tick(time){
      if(!playing||!data)return;
      if(last&&time-last<60){frame=requestAnimationFrame(tick);return;}
      const elapsed=last?Math.min(time-last,150):0;last=time;
      if(delay>0)delay-=elapsed;
      else{
        const previous=Math.floor(position);position=Math.min(data.points.length-1,position+elapsed/12000*Math.max(1,data.points.length-1));
        if(data.events.some(e=>eventIndex(data.points,e)>previous&&eventIndex(data.points,e)<=Math.floor(position)))delay=450;
      }
      render();if(position>=data.points.length-1){stop();return;}frame=requestAnimationFrame(tick);
    }
    function play(){
      if(!data?.points.length)return;if(position>=data.points.length-1)position=0;
      playing=true;last=0;delay=0;el('replay-complete').hidden=true;frame=requestAnimationFrame(tick);
    }
    async function load(){
      const seq=++token,account=generation();stop();data=null;position=0;selected=null;chart.hidden=true;chart.replaceChildren();list.replaceChildren();
      el('replay-status').textContent='등록한 룰로 실제 저장 일봉을 확인하고 있어요…';el('replay-position').textContent='';el('replay-detail').textContent='';el('replay-complete').hidden=true;el('replay-toolbar').hidden=true;el('replay-retry').hidden=true;
      try{
        const result=await fetchData(request);if(seq!==token||account!==generation()||!dialog.open)return;
        data=result;el('replay-title').textContent=result.name+' · '+(result.mode==='records'?'실제 운용 기록':'과거 1년 알림 미리 보기');
        el('replay-status').textContent=result.points.length?result.start+' ~ '+result.end+' · 저장된 '+result.points.length+'거래일'+(result.partial?' · 1년 전체 데이터가 없어 확인 가능한 기간만 표시해요.':'')+(result.warmup_missing?' · '+result.warmup_missing+'일은 지표 계산에 필요한 데이터가 부족해요.':''):'저장된 최근 1년 일봉이 아직 없어요. 룰 등록은 완료됐으며 서버가 일봉을 준비한 뒤 다시 볼 수 있어요.';
        el('replay-note').textContent=result.mode==='records'?'실제 저장된 신호·가상 거래 기록입니다. 차트 선은 일봉이고 표식은 기록의 실제 가격입니다. 날짜 목록에서 관측 시각을 확인하세요. 캐릭터는 마지막 저장 일봉에 위치합니다.':'과거 일봉 종가로 다시 계산한 알림 예시입니다. 실제 장중 알림 시점·횟수와 다를 수 있어요. 평단가 기준은 현재 등록값을 과거 전체에 고정 적용하며 실제 주문·푸시·거래 기록을 만들지 않습니다.';
        if(!result.points.length)return;
        chart.hidden=false;el('replay-toolbar').hidden=false;el('replay-progress').max=String(result.points.length-1);renderList();
        position=result.mode==='records'?result.points.length-1:0;render();
        if(result.mode==='history'&&!matchMedia('(prefers-reduced-motion: reduce)').matches)play();
      }catch(error){if(seq===token&&account===generation()&&dialog.open){el('replay-status').textContent='차트를 불러오지 못했어요. 룰 등록과 알림 감시는 유지됩니다. '+error.message;el('replay-retry').hidden=false;}}
    }
    function open(id,symbol,mode='history'){
      close();request={id,symbol,mode};el('replay-title').textContent=mode==='records'?'실제 운용 기록 차트':'과거 1년 알림 미리 보기';
      if(!dialog.open)dialog.showModal();el('replay-close').focus();void load();
    }
    el('replay-close').onclick=close;dialog.addEventListener('cancel',event=>{event.preventDefault();close();});dialog.addEventListener('close',()=>{stop();});
    el('replay-toggle').onclick=()=>playing?stop():play();el('replay-finish').onclick=()=>{if(!data)return;stop();position=data.points.length-1;render();};
    el('replay-progress').oninput=()=>{if(!data)return;stop();position=Number(el('replay-progress').value);el('replay-complete').hidden=true;render();};
    el('replay-retry').onclick=()=>void load();
    new ResizeObserver(()=>{if(dialog.open&&data)render();}).observe(chart);
    return {open,close};
  }
  const exported={mount,eventIndex,clusters};if(typeof module!=='undefined')module.exports=exported;else root.RuleReplay=exported;
})(typeof globalThis!=='undefined'?globalThis:this);
