/* Stored daily data only: opening a chart never requests upstream quotes. */
(function(root){
  const labels={price:'장 마감 가격',rsi:'주가 온도계 (RSI)',trading_volume:'거래량 (주)',volume:'평소 대비 거래량 (배)',drawdown:'52주 최고가 대비 하락폭 (%)',ma_distance:'20일 평균가보다 낮은 비율 (%)'};
  function periodRows(rows,days){
    if(!rows.length || !Number(days))return rows;
    const end=Date.parse(rows[rows.length-1].day+'T00:00:00Z');
    return rows.filter(r=>Date.parse(r.day+'T00:00:00Z')>=end-Number(days)*86400000);
  }
  function mount(fetchChart){
    const el=id=>document.getElementById(id),canvas=el('stock-chart'),ctx=canvas.getContext('2d');
    let data=null,sequence=0,hover=null;
    const cache=new Map();
    function draw(){
      const rows=periodRows(data?.series || [],el('chart-period').value),metric=el('chart-metric').value;
      const width=Math.max(280,canvas.clientWidth || 720),height=330,dpr=Math.min(2,window.devicePixelRatio || 1);
      canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,width,height);
      const values=rows.map(r=>r[metric]).filter(v=>v!==null && v!==undefined && Number.isFinite(Number(v))).map(Number);
      if(!values.length){el('chart-point').textContent=data?'이 기간의 지표가 준비되지 않았어요. 가격이나 다른 지표를 선택해 주세요.':'종목을 골라 차트 보기를 눌러 주세요.';return;}
      let low=Math.min(...values),high=Math.max(...values);
      if(metric==='price')for(const r of rows)if(r.ma20!=null){low=Math.min(low,Number(r.ma20));high=Math.max(high,Number(r.ma20));}
      if(metric==='rsi'){low=0;high=100;}
      const pad=(high-low)*.08 || Math.max(Math.abs(high)*.05,1);if(metric!=='rsi'){low-=pad;high+=pad;}
      const left=78,right=width-20,top=20,bottom=286;
      const x=i=>left+(right-left)*i/Math.max(1,rows.length-1),y=v=>bottom-(Number(v)-low)/(high-low)*(bottom-top);
      ctx.font='12px sans-serif';ctx.textBaseline='middle';ctx.fillStyle='#465570';ctx.strokeStyle='#e1e7ef';ctx.lineWidth=1;
      for(let n=0;n<=4;n++){const v=low+(high-low)*n/4,yy=y(v);ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(right,yy);ctx.stroke();ctx.fillText(v.toLocaleString('ko-KR',{maximumFractionDigits:metric==='price'?2:1}),4,yy);}
      function line(key,color){ctx.strokeStyle=color;ctx.lineWidth=key==='price'?2.5:2;ctx.beginPath();let started=false;rows.forEach((r,i)=>{const v=r[key];if(v==null || !Number.isFinite(Number(v))){started=false;return;}if(!started){ctx.moveTo(x(i),y(v));started=true;}else ctx.lineTo(x(i),y(v));});ctx.stroke();}
      line(metric,'#315de2');if(metric==='price')line('ma20','#c4732a');
      ctx.fillStyle='#465570';ctx.textAlign='left';ctx.fillText(rows[0].day,left,313);ctx.textAlign='right';ctx.fillText(rows[rows.length-1].day,right,313);ctx.textAlign='left';
      const index=hover===null?rows.length-1:Math.max(0,Math.min(rows.length-1,hover)),r=rows[index],value=r[metric];
      el('chart-point').textContent=r.day+' · '+labels[metric]+' '+(value==null?'데이터 없음':Number(value).toLocaleString('ko-KR',{maximumFractionDigits:2})+(metric==='price'?' '+data.currency:''))+(metric==='price' && r.ma20!=null?' · 20일 평균 '+Number(r.ma20).toLocaleString('ko-KR',{maximumFractionDigits:2}):'');
      if(hover!==null){ctx.strokeStyle='#8996ae';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x(index),top);ctx.lineTo(x(index),bottom);ctx.stroke();}
      canvas.setAttribute('aria-label',data.name+' '+labels[metric]+' '+rows[0].day+'부터 '+rows[rows.length-1].day+'까지. 날짜별 값은 아래 설명에서 확인하세요.');
    }
    async function open(symbol){
      const run=++sequence;hover=null;data=null;el('chart-status').textContent='서버에 저장한 일봉을 불러오고 있어요.';el('stock-chart-title').textContent='종목 차트';draw();
      try{
        const saved=cache.get(symbol),result=saved && Date.now()-saved.at<300000?saved.data:await fetchChart(symbol);
        if(run!==sequence)return;
        cache.set(symbol,{at:Date.now(),data:result});data=result;el('chart-symbol').value=symbol;el('stock-chart-title').textContent=result.name+' · '+result.symbol;
        el('chart-status').textContent=result.series.length?result.source+' · 실제 일봉 '+result.series[0].day+' ~ '+result.series[result.series.length-1].day+' · 장이 끝난 가격이며 장중 시세와 달라요.':'이 종목의 저장된 일봉을 준비하고 있어요. 잠시 후 다시 확인해 주세요.';draw();
      }catch(error){if(run===sequence){el('chart-status').textContent=error.message;draw();}}
    }
    el('chart-load').onclick=()=>open(el('chart-symbol').value);
    el('chart-symbol').onchange=()=>open(el('chart-symbol').value);
    for(const id of ['chart-period','chart-metric'])el(id).onchange=()=>{hover=null;draw();};
    canvas.onpointermove=event=>{const rect=canvas.getBoundingClientRect(),rows=periodRows(data?.series || [],el('chart-period').value);if(!rows.length)return;hover=Math.round((event.clientX-rect.left-78)/(rect.width-98)*(rows.length-1));draw();};
    canvas.onpointerleave=()=>{hover=null;draw();};
    canvas.onkeydown=event=>{const rows=periodRows(data?.series || [],el('chart-period').value);if(!rows.length || !['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();hover=event.key==='Home'?0:event.key==='End'?rows.length-1:Math.max(0,Math.min(rows.length-1,(hover??rows.length-1)+(event.key==='ArrowLeft'?-1:1)));draw();};
    window.addEventListener('resize',draw);
    return {open,draw,reset(){sequence++;data=null;hover=null;cache.clear();draw();}};
  }
  const api={mount,periodRows};if(typeof module!=='undefined' && module.exports)module.exports=api;else root.StockCharts=api;
})(typeof window==='undefined'?{}:window);
