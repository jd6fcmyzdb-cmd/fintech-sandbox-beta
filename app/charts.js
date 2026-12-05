/* Stored daily data only: opening a chart never requests upstream quotes. */
(function(root){
  const labels={price:'장 마감 가격',rsi:'주가 온도계 (RSI)',trading_volume:'거래량 (주)',volume:'평소 대비 거래량 (배)',drawdown:'52주 최고가 대비 하락폭 (%)',ma_distance:'20일 평균가보다 낮은 비율 (%)'};
  function periodRows(rows,days){
    if(!rows.length || !Number(days))return rows;
    const end=Date.parse(rows[rows.length-1].day+'T00:00:00Z');
    return rows.filter(r=>Date.parse(r.day+'T00:00:00Z')>=end-Number(days)*86400000);
  }
  function lineValues(line,series){
    if(!line.period)return series.map(()=>Number(line.value));
    return series.map((_,i)=>{const window=series.slice(i+1-line.period,i+1);return i+1<line.period || window.some(r=>r.price==null)?null:window.reduce((sum,r)=>sum+Number(r.price),0)/line.period;});
  }
  function displaySeries(series,events){
    if(!series.length)return series;
    const last=series[series.length-1].day;
    const days=[...new Set(events.filter(e=>e.day>last).map(e=>e.day))].sort();
    return series.concat(days.map(day=>({day,price:null,pendingDaily:true})));
  }
  function eventPoints(events,rows,metric){
    const days=new Map(rows.map((r,i)=>[r.day,i]));
    return events.filter(e=>days.has(e.day)).map(e=>{
      const i=days.get(e.day),actual=metric==='price'?e.price:e.metrics?.[metric];
      const value=actual??rows[i][metric];
      return {...e,index:i,value,dailyAnchor:actual==null,drawable:value!=null && Number.isFinite(Number(value)),pendingDaily:!!rows[i].pendingDaily};
    });
  }
  function mount(fetchChart){
    const el=id=>document.getElementById(id),canvas=el('stock-chart'),ctx=canvas.getContext('2d');
    let data=null,sequence=0,hover=null,selectedEvent=null;
    const selectedLines=new Set();
    const cache=new Map();
    const eventColors={alert:'#7047b8',signal_buy:'#b36b11',signal_sell:'#b36b11',fill_buy:'#087e68',fill_sell:'#c13e51'};
    function renderControls(focus){
      const box=el('chart-lines');box.replaceChildren();selectedLines.clear();let defaults=0;
      for(const line of data?.lines || []){
        const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';
        input.checked=focus?.rule_id?line.rule_id===focus.rule_id:focus?.strategy_id?line.strategy_id===focus.strategy_id:line.active && defaults++<5;
        if(input.checked)selectedLines.add(line.id);
        input.onchange=()=>{input.checked?selectedLines.add(line.id):selectedLines.delete(line.id);draw();};
        label.append(input,document.createTextNode(line.label+(!line.active?' · 종료된 설정':'')));box.append(label);
      }
      if(!box.childNodes.length)box.textContent='이 종목에 등록한 기준선이 없어요. 알림 규칙에서 먼저 설정해 주세요.';
    }
    function renderEvents(events,rows){
      const box=el('chart-events');box.replaceChildren();
      const shown=hover===null?events.slice().reverse().slice(0,5):events.filter(e=>e.day===rows[Math.max(0,Math.min(rows.length-1,hover))]?.day).reverse();
      el('chart-event-count').textContent='실제 기록 '+events.length+'건'+(hover===null?'':' · 선택한 날짜 '+shown.length+'건');
      el('chart-records-summary').textContent='더보기 · 알림·가상 매매 기록'+(data?.events_truncated?' (최근 기록 일부)':'');
      for(const e of shown){
        const item=document.createElement('li'),button=document.createElement('button'),detail=document.createElement('p');button.type='button';
        button.textContent=e.label;button.className='quiet';button.onclick=()=>{selectedEvent=e.id;hover=e.index;draw();};
        detail.textContent='관측 '+new Date(e.observed*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' KST'+(e.price!=null?' · 당시 가격 '+Number(e.price).toLocaleString('ko-KR')+' '+data.currency:'')+' · 서버 기록 '+new Date(e.created*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' KST'+(!e.drawable?' · 당시 지표값이 없어 이 지표에 점을 표시하지 않아요.':e.pendingDaily?' · 아직 일봉이 확정되지 않아 실제 기록 점만 표시해요.':e.dailyAnchor?' · 이 지표의 점은 해당 날짜의 일봉 위치예요.':'');
        item.append(button,detail);if(e.id===selectedEvent)item.className='selected-event';box.append(item);
      }
      if(!shown.length){const item=document.createElement('li');item.textContent='이 기간·날짜에 표시할 실제 기록이 없어요.';box.append(item);}
    }
    function draw(){
      if(el('stock-chart-output').hidden)return;
      const series=displaySeries(data?.series || [],data?.events || []),rows=periodRows(series,el('chart-period').value),metric=el('chart-metric').value;
      const width=Math.max(280,canvas.clientWidth || 720),height=330,dpr=Math.min(2,window.devicePixelRatio || 1);
      canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,width,height);
      const values=rows.map(r=>r[metric]).filter(v=>v!==null && v!==undefined && Number.isFinite(Number(v))).map(Number);
      const lines=(data?.lines || []).filter(l=>l.metric===metric && selectedLines.has(l.id)).map(l=>({...l,values:lineValues(l,series)}));
      const visibleEvents=eventPoints((data?.events || []).filter(e=>el('chart-show-events').checked),rows,metric);
      const drawableEvents=visibleEvents.filter(e=>e.drawable);
      renderEvents(visibleEvents,rows);
      if(!values.length){canvas.setAttribute('aria-label','표시할 차트 데이터가 없습니다.');el('chart-point').textContent=data?'이 기간의 지표가 준비되지 않았어요. 가격이나 다른 지표를 선택해 주세요.':'종목을 골라 차트 보기를 눌러 주세요.';return;}
      let low=Math.min(...values),high=Math.max(...values);
      for(const l of lines)for(let i=series.length-rows.length;i<series.length;i++){const v=l.values[i];if(v!=null){low=Math.min(low,v);high=Math.max(high,v);}}
      for(const e of drawableEvents){low=Math.min(low,Number(e.value));high=Math.max(high,Number(e.value));}
      if(metric==='price')for(const r of rows)if(r.ma20!=null){low=Math.min(low,Number(r.ma20));high=Math.max(high,Number(r.ma20));}
      if(metric==='rsi'){low=0;high=100;}
      const pad=(high-low)*.08 || Math.max(Math.abs(high)*.05,1);if(metric!=='rsi'){low-=pad;high+=pad;}
      const left=78,right=width-20,top=20,bottom=286;
      const x=i=>left+(right-left)*i/Math.max(1,rows.length-1),y=v=>bottom-(Number(v)-low)/(high-low)*(bottom-top);
      ctx.font='12px sans-serif';ctx.textBaseline='middle';ctx.fillStyle='#465570';ctx.strokeStyle='#e1e7ef';ctx.lineWidth=1;
      for(let n=0;n<=4;n++){const v=low+(high-low)*n/4,yy=y(v);ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(right,yy);ctx.stroke();ctx.fillText(v.toLocaleString('ko-KR',{maximumFractionDigits:metric==='price'?2:1}),4,yy);}
      function line(key,color){ctx.strokeStyle=color;ctx.lineWidth=key==='price'?2.5:2;ctx.beginPath();let started=false;rows.forEach((r,i)=>{const v=r[key];if(v==null || !Number.isFinite(Number(v))){started=false;return;}if(!started){ctx.moveTo(x(i),y(v));started=true;}else ctx.lineTo(x(i),y(v));});ctx.stroke();}
      line(metric,'#315de2');if(metric==='price')line('ma20','#c4732a');
      ctx.setLineDash([5,4]);
      lines.forEach((l,n)=>{ctx.strokeStyle=['#7047b8','#087e68','#b36b11','#c13e51','#576579'][n%5];ctx.lineWidth=1.7;ctx.beginPath();let started=false;rows.forEach((_,i)=>{const v=l.values[series.length-rows.length+i];if(v==null){started=false;return;}if(!started){ctx.moveTo(x(i),y(v));started=true;}else ctx.lineTo(x(i),y(v));});ctx.stroke();});ctx.setLineDash([]);
      drawableEvents.forEach((e,n)=>{const xx=x(e.index)+(n%3-1)*3,yy=y(e.value);ctx.fillStyle=eventColors[e.kind] || '#7047b8';ctx.beginPath();ctx.arc(xx,yy,e.id===selectedEvent?7:5,0,Math.PI*2);ctx.fill();ctx.strokeStyle='#fff';ctx.lineWidth=1.3;ctx.stroke();});
      ctx.fillStyle='#465570';ctx.textAlign='left';ctx.fillText(rows[0].day,left,313);ctx.textAlign='right';ctx.fillText(rows[rows.length-1].day,right,313);ctx.textAlign='left';
      const index=hover===null?rows.length-1:Math.max(0,Math.min(rows.length-1,hover)),r=rows[index],value=r[metric];
      el('chart-point').textContent=r.day+' · '+(r.pendingDaily?'확정 일봉 대기 · 실제 관측 기록만 표시해요.':labels[metric]+' '+(value==null?'데이터 없음':Number(value).toLocaleString('ko-KR',{maximumFractionDigits:2})+(metric==='price'?' '+data.currency:''))+(metric==='price' && r.ma20!=null?' · 20일 평균 '+Number(r.ma20).toLocaleString('ko-KR',{maximumFractionDigits:2}):''));
      if(hover!==null){ctx.strokeStyle='#8996ae';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x(index),top);ctx.lineTo(x(index),bottom);ctx.stroke();}
      canvas.setAttribute('aria-label',data.name+' '+labels[metric]+' '+rows[0].day+'부터 '+rows[rows.length-1].day+'까지. 날짜별 값은 아래 설명에서 확인하세요.');
    }
    async function open(symbol,focus){
      el('stock-chart-output').hidden=false;const run=++sequence;hover=null;data=null;el('chart-records').open=!!focus?.event_id;el('chart-status').textContent='일봉을 불러오는 중이에요.';el('stock-chart-title').textContent='종목 차트';draw();
      try{
        const saved=cache.get(symbol),result=!focus && saved && Date.now()-saved.at<30000?saved.data:await fetchChart(symbol);
        if(run!==sequence)return;
        cache.set(symbol,{at:Date.now(),data:result});data=result;selectedEvent=focus?.event_id || null;
        renderControls(focus);
        if(focus?.rule_id || focus?.strategy_id){const line=result.lines?.find(l=>(focus.rule_id!=null && l.rule_id===focus.rule_id) || (focus.strategy_id!=null && l.strategy_id===focus.strategy_id));if(line)el('chart-metric').value=line.metric;el('chart-period').value='0';}
        el('chart-symbol').value=symbol;el('stock-chart-title').textContent=result.name+' · '+result.symbol;
        const event=result.events?.find(e=>e.id===selectedEvent);if(event){const index=periodRows(displaySeries(result.series,result.events || []),el('chart-period').value).findIndex(r=>r.day===event.day);hover=index>=0?index:null;}
        el('chart-status').textContent=result.series.length?result.series[result.series.length-1].day+' 일봉 기준 · '+result.source:'저장된 일봉을 준비 중이에요.';draw();
      }catch(error){if(run===sequence){el('chart-status').textContent=error.message;draw();}}
    }
    el('chart-load').onclick=()=>open(el('chart-symbol').value,{});
    el('chart-symbol').onchange=()=>{sequence++;data=null;hover=null;el('stock-chart-output').hidden=true;el('chart-status').textContent='차트 보기를 누르면 선택한 종목의 차트가 표시돼요.';};
    for(const id of ['chart-period','chart-metric'])el(id).onchange=()=>{hover=null;draw();};
    el('chart-show-events').onchange=draw;
    canvas.onpointermove=event=>{const rect=canvas.getBoundingClientRect(),rows=periodRows(displaySeries(data?.series || [],data?.events || []),el('chart-period').value);if(!rows.length)return;hover=Math.round((event.clientX-rect.left-78)/(rect.width-98)*(rows.length-1));draw();};
    canvas.onpointerleave=()=>{hover=null;draw();};
    canvas.onkeydown=event=>{const rows=periodRows(displaySeries(data?.series || [],data?.events || []),el('chart-period').value);if(!rows.length || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();hover=event.key==='Home'?0:event.key==='End'?rows.length-1:Math.max(0,Math.min(rows.length-1,(hover??rows.length-1)+(event.key==='ArrowLeft'?-1:1)));draw();};
    window.addEventListener('resize',draw);
    return {open,draw,reset(){sequence++;data=null;hover=null;selectedEvent=null;selectedLines.clear();el('chart-lines').replaceChildren();el('chart-records').open=false;cache.clear();el('stock-chart-output').hidden=true;}};
  }
  const api={mount,periodRows,lineValues,eventPoints,displaySeries};if(typeof module!=='undefined' && module.exports)module.exports=api;else root.StockCharts=api;
})(typeof window==='undefined'?{}:window);
