/* Plain-language view over the same rule editor. Never saves or changes a rule on its own. */
(function(root){
 'use strict';
 function explain(c){
  if(!c)return [];const up=c.direction==='rise',above=up?'위':'아래',rows=[];
  if(c.price_ma?.enabled)rows.push(`주가가 최근 ${c.price_ma.period}일 평균 가격 ${above}에 있어요. (SMA)`);
  if(c.rsi?.enabled)rows.push(`최근 상승·하락 강도가 ${c.rsi.value}점 ${up?'이상이에요':'이하예요'}. (RSI 14)`);
  if(c.ma_cross?.enabled)rows.push(`${c.ma_cross.fast}일 평균 가격이 ${c.ma_cross.slow}일 평균 가격 ${above}에 있어요.`);
  if(c.volume?.enabled)rows.push(`거래량이 이전 20일 평균의 ${c.volume.ratio}배 이상이에요.`);
  if(c.adx?.enabled)rows.push(`추세 강도가 ${c.adx.value}점 이상이고 ${up?'상승':'하락'} 압력이 우세해요. (ADX·DI)`);
  if(c.returns?.enabled){if(c.returns.profit_enabled)rows.push(`별도 알림: 내 평균 매수가보다 ${c.returns.take_profit}% 올랐을 때.`);if(c.returns.loss_enabled)rows.push(`별도 알림: 내 평균 매수가보다 ${c.returns.stop_loss}% 내렸을 때.`);}
  return rows;
 }
 function parse(text,current){
  // Entire input must match the supported grammar. Never silently drop a clause.
  const parts=String(text).trim().split(/\s*(?:그리고|,|\n)\s*/);if(!parts.length||parts.length>5||parts.some(p=>!p))throw Error('지원하는 조건을 ‘그리고’로 연결해 주세요.');
  const values={},directions=new Set();
  for(const part of parts){let m,key,value,dir;
   if(m=/^RSI\s*(\d+)\s*(이상|이하)$/i.exec(part)){key='rsi';value={value:Number(m[1])};dir=m[2]==='이상'?'rise':'fall';if(value.value>100)throw Error('RSI는 0~100점이에요.');}
   else if(m=/^(\d+)일\s*평균선\s*(위|아래)$/.exec(part)){key='price_ma';value={period:Number(m[1])};dir=m[2]==='위'?'rise':'fall';if(value.period<2||value.period>250)throw Error('평균 기간은 2~250일이에요.');}
   else if(m=/^거래량\s*(\d+(?:\.\d+)?)배\s*이상$/.exec(part)){key='volume';value={ratio:Number(m[1])};if(value.ratio<1||value.ratio>5||Math.abs(value.ratio*10-Math.round(value.ratio*10))>1e-8)throw Error('거래량은 1~5배, 0.1배 간격으로 입력해 주세요.');}
   else if(m=/^ADX\s*(\d+)\s*이상$/i.exec(part)){key='adx';value={value:Number(m[1])};if(value.value<5||value.value>60)throw Error('ADX는 5~60점이에요.');}
   else throw Error('이 문장은 자동 적용할 수 없어요. 예시 형식으로 입력하거나 세부 기준을 직접 수정해 주세요.');
   if(values[key])throw Error('같은 지표는 한 번만 입력해 주세요.');values[key]=value;if(dir)directions.add(dir);
  }
  if(directions.size>1)throw Error('한쪽 조건에서는 지표 방향을 같게 설정해 주세요. 복합 방향 문장은 자동 적용하지 않아요.');
  const result=JSON.parse(JSON.stringify(current));for(const key of ['price_ma','rsi','ma_cross','volume','adx'])result[key].enabled=false;
  for(const [key,value] of Object.entries(values))result[key]={...result[key],...value,enabled:true};
  if(result.returns)result.returns.enabled=false;
  result.direction=[...directions][0]||current.direction;result.enabled=true;return result;
 }
 function mount(context,apply){
  const el=id=>document.getElementById(id),panel=el('paper-panel'),details=el('beginner-details');if(!panel||!details)return;
  let identity='';
  const node=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e;};
  function sync(){const c=context();if(!c)return;const key=c.stage+'|'+c.template;
   if(identity!==key){identity=key;details.open=c.template==='직접 설정'||!explain(c.config).length;el('beginner-text-status').textContent='';el('beginner-text-input').value='';}
   const rows=explain(c.config);el('beginner-title').textContent=(c.side==='buy'?'살 조건을':'팔 조건을')+' 이렇게 확인해요';
   el('beginner-conditions').replaceChildren(...rows.map(r=>node('li',r)));
   el('beginner-note').textContent=rows.length?'선택한 지표가 모두 맞는 상태로 새로 바뀌면 알려요. 지표 알림은 장 마감 후 확인하며, 평단가 기준 알림은 별도로 확인해요.':'예시 투자룰을 선택하거나 아래에서 사용할 지표를 골라주세요.';
  }
  el('trade-advanced').addEventListener('input',sync);el('trade-advanced').addEventListener('change',sync);
  new MutationObserver(sync).observe(panel,{attributes:true,attributeFilter:['data-wizard-stage']});
  el('beginner-text-apply').onclick=()=>{try{const c=context();if(!c)throw Error('조건을 설정하는 단계에서 사용해 주세요.');const draft=parse(el('beginner-text-input').value,c.config);apply(draft);sync();el('beginner-text-status').textContent='조건 초안에 적용했어요. 위 요약과 세부 기준을 확인한 뒤 다음 단계로 진행하세요. 아직 등록되지 않았어요.';}catch(e){el('beginner-text-status').textContent=e.message;}};
  sync();return {sync};
 }
 const api={explain,parse,mount};if(typeof module!=='undefined')module.exports=api;else root.BeginnerGuide=api;
})(typeof window==='undefined'?{}:window);
