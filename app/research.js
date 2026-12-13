/* Read-only evidence viewer. External text is always rendered as textContent. */
(function(root){
 'use strict';
 const stamp=value=>value?new Date(value*1000).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})+' KST':'미확인';
 function safeUrl(value){try{const u=new URL(value);return u.protocol==='https:'&&['finance.yahoo.com','fred.stlouisfed.org','dart.fss.or.kr','www.sec.gov','apiportal.koreainvestment.com'].includes(u.hostname)&&!u.username&&!u.password?u.href:null;}catch{return null;}}
 function deltaText(value,unit){if(value===null||value===undefined)return '비교할 이전 관측 없음';const n=Number(value);return (n>0?'+':'')+n.toLocaleString('ko-KR',{maximumFractionDigits:4})+(unit==='%'?'%p':' '+unit)+' · 이전 관측 대비';}
 function valueText(values){const labels={current:'현재',reference:'비교 기준',pct:'변화율(%)',rsi:'RSI',adx:'ADX',plus_di:'+DI',minus_di:'−DI',value:'관측값',ma20:'20일 평균',change20_pct:'20관측 변화(%)',change_pp:'변화(%p)',reference_date:'비교 관측일',yoy_pct:'전년 동월 대비(%)',previous_yoy_pct:'이전 전년 동월 대비(%)',previous:'전년 동일 기간',currency:'통화',period:'기간',basis:'재무제표',previous_period:'전년 비교 기간',filed:'공시 접수일',form:'보고서'};return Object.entries(values).map(([k,v])=>`${labels[k]||k}: ${typeof v==='number'?v.toLocaleString('ko-KR',{maximumFractionDigits:4}):v==='CFS'?'연결':v==='OFS'?'별도':v==='entity-wide'?'기업 전체(SEC)':v}`).join(' / ');}
 const pct=(v,unit='%')=>v===null||v===undefined?'평가 대기':(v>0?'+':'')+Number(v).toLocaleString('ko-KR',{maximumFractionDigits:2})+unit;
 function forwardSummary(f){return !f?'성과 기록 준비 중':f.total?`방향 신호 ${f.total}건 누적 · 기간이 지난 기록만 평가해요.`:'성과 검증 시작 · 아직 관측된 상승·하락 신호가 없어요.';}
 function mount(fetchData,generation,savePreference){
  const el=id=>document.getElementById(id),panel=el('research-panel'),cache=new Map();let token=0,loaded=false,pendingSymbol='';
  function node(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;}
  function link(label,url){const safe=safeUrl(url);if(!safe)return node('span',label);const a=node('a',label);a.href=safe;a.target='_blank';a.rel='noopener noreferrer';return a;}
  function details(title,lines){const d=node('details',undefined,'research-detail');d.append(node('summary',title));for(const text of lines)d.append(node('p',text));return d;}
  function renderAnalysis(a){
   el('research-signal').dataset.signal=a.state||'hold';
   const coverage=a.coverage||{},count=Object.values(coverage).filter(Boolean).length;
   el('research-score').textContent=a.score===undefined?'자료 준비 중':`참고 점수 ${a.score>0?'+':''}${a.score} · 자료 4종류 중 ${count}종류 확인`;
   el('research-signal-date').textContent=a.day?`완료 일봉 ${a.day} · 최근 점검 ${stamp(a.evaluated_at||a.generated_at)} · ${a.version}`:'서버가 저장된 자료로 순서대로 분석해요.';
   el('research-coverage').textContent=(a.blocks||[]).length?a.blocks.slice(0,2).join(' '):!coverage.disclosure?'공시 실적 미반영 · 시세·시장·거시 기준의 부분 분석이에요.':'시세·시장·거시·공시 실적을 반영했어요.';
   const summary=el('research-signal-summary');summary.replaceChildren();
   for(const [title,items] of [['상승 쪽 근거',a.reasons||[]],['하락 쪽·반대 근거',a.counter_reasons||[]]]){const box=node('div');box.append(node('strong',title),node('p',items.length?items.join(' · '):'현재 반영된 근거 없음'));summary.append(box);}
   const caution=el('research-signal-cautions');caution.replaceChildren();
   for(const text of [...(a.blocks||[]),...(a.warnings||[])])caution.append(node('li',text));
   el('research-method').textContent=(a.method||'')+' '+(a.thresholds||'');
   const facts=el('research-signal-facts');facts.replaceChildren();
   for(const f of a.facts||[]){const card=node('article',undefined,'research-fact');card.append(node('strong',`${f.title} · ${f.score>0?'+':''}${f.score}점`),node('p',valueText(f.value)),node('p',f.rule),node('small',`${f.source} · 기준 ${f.date}`),link('원문·자료',f.url));facts.append(card);}
   const history=el('research-signal-history');history.replaceChildren();
   for(const r of a.history||[])history.append(node('li',`${stamp(r.created)} · ${r.decision} · ${r.score>0?'+':''}${r.score}점 · 기록 #${r.id}`));
   if(!a.history?.length)history.append(node('li','조건·관측이 바뀌면 분석 이력이 쌓여요.'));
   renderForward(a.forward);
  }
  function renderForward(f){
   const box=el('research-forward');if(!box)return;box.replaceChildren();
   box.append(node('strong',forwardSummary(f)));
   if(!f)return;
   box.append(node('p',`기록 시작 ${stamp(f.started_at)} · 현재 모델의 이 종목 기록이에요.`));
   const groups=node('div',undefined,'research-grid');
   for(const direction of ['rise','fall']){const card=node('article',undefined,'research-fact');card.append(node('h4',direction==='rise'?'상승 신호 → 보유 가정':'하락 신호 → 현금 대기 가정'));
    for(const r of (f.summaries||[]).filter(r=>r.direction===direction)){const row=node('div',undefined,'research-outcome-row');row.append(node('strong',`${r.horizon}거래일 · 평가 ${r.matured} / 대기 ${r.pending}건`));
     if(!r.matured)row.append(node('p','평가 기간이 지난 기록이 아직 없어요.'));
     else row.append(node('p',`평균 가정 수익률 ${pct(r.mean_action_pct)} · 단순 보유 ${pct(r.mean_hold_pct)}`),node('p',`보유 대비 차이 ${pct(r.mean_excess_pp,'%p')} · 보유 최대 하락폭 평균 ${pct(r.mean_drawdown_pct)}`),node('small',`방향 일치 ${r.correct}/${r.matured}건 · 변동 없음 ${r.flat}건. 독립 표본이나 예측 정확도 검정이 아니에요.`));
     card.append(row);
    }groups.append(card);
   }box.append(groups);
   box.append(details('평가 방법·해석할 때 주의할 점',[f.note,'신호 확인일 다음 거래일 종가부터 5·20·60거래일 후를 비교해요. 거래소 휴장일은 제외해요.',
    'Yahoo 수정 종가로 배당·분할 조정을 반영한 비율을 계산해요. 필요한 거래일의 수정 종가가 빠지면 평가를 보류해요. 기존 시세·룰 판정 가격은 바꾸지 않아요.',
    '상승은 보유, 하락은 무이자 현금 대기 가정이에요. 공매도하지 않으며 수수료·세금·체결 차이를 제외해요. 같은 기간 단순 보유를 기준으로 비교해요.',
    '종목·기간이 겹치는 개별 사건의 평균이며, 실제 계좌나 연속 매매 전략의 수익률이 아니에요. 상승 가정 수익률은 단순 보유와 같으므로 이것만으로 초과 수익을 입증할 수 없어요.',
    '반복 점검은 표본을 늘리지 않아요. 방향이 바뀌면 기록하되 종목·방향·거래소 날짜별 하루 1건만 남겨요. 모델별 기록과 원래 근거를 별도로 보존해요.',
    '성과는 약 6시간마다 저장된 일봉으로 확인해요. 확정 결과는 처음 평가에 사용한 가격과 함께 보존하므로 이후 공급처 정정과 다를 수 있어요.',`모델 ${f.model}`]));
   const recent=node('details',undefined,'research-detail');recent.append(node('summary','최근 신호·평가 진행 보기'));
   for(const event of f.events||[]){const card=node('article',undefined,'research-fact');card.append(node('strong',`${event.direction==='rise'?'상승':'하락'} · ${stamp(event.observed)}`),node('p',event.progress?.entry_day?'가정 진입일 '+event.progress.entry_day:'다음 거래일 기준가 확인 대기'));
    for(const h of [5,20,60]){const r=event.outcomes.find(r=>r.horizon===h);const status=event.progress?.horizons?.[String(h)];card.append(node('p',r?`${h}거래일 (${r.exit_day}) · 가정 ${pct(r.action_pct)} / 보유 ${pct(r.hold_pct)}`:`${h}거래일 · ${status==='missing_adjusted_data'?'가격 누락 · 평가 보류':'기간 경과·자료 확인 대기'}`));}recent.append(card);
   }box.append(recent);
  }
  function render(data){
   el('research-status').textContent=data.enabled?'서버가 별도로 수집한 자료예요. 화면 새로고침은 저장된 결과만 읽어요.':'수집이 중지된 환경이에요. 저장된 자료만 표시해요.';
   el('research-decision').textContent=data.analysis.decision;
   el('research-note').textContent=data.analysis.note||'분석에 필요한 저장 자료를 확인 중이에요.';
   renderAnalysis(data.analysis);
   if(data.analysis.forward&&el('research-forward')){for(const [name,worker] of Object.entries(data.analysis_workers||{}))if(worker.retrying||!worker.healthy)el('research-forward').prepend(node('p',(name==='signals'?'신호 기록':'성과 평가')+' 작업이 지연되어 재시도 중이에요. 마지막 확인 '+stamp(worker.last_success),'research-error'));}
   el('research-signal').hidden=false;
   el('research-signal-push').checked=Boolean(data.signal_preferences?.enabled);
   el('research-signal-push-note').textContent=data.signal_preferences?.note||'';
   el('research-reference').textContent='조회 '+stamp(data.generated_at)+' · 근거 ID '+data.evidence_id;
   const prices=el('research-price');prices.replaceChildren();
   for(const row of data.market_evidence){const item=node('div',undefined,'research-fact');item.append(node('strong',row.label),node('p',row.value?Number(row.value).toLocaleString('ko-KR')+' · '+(row.eligible?'기존 알림 룰 판정 가능':'기존 알림 룰의 장중 판정은 대기'):row.date||'일봉 확인 중'),details('출처·기준 확인',[row.source,'가격 기준 '+(row.date||stamp(row.observed_at)),'서버 수신 '+stamp(row.collected_at),row.note||'가격·일봉과 현재 시각을 구분해 확인하세요.']));if(row.url)item.append(link('원문·공급처',row.url));prices.append(item);}
   if(!data.market_evidence.length)prices.append(node('p','종목 시세 근거를 아직 수집하지 못했어요.'));
   const cards=el('research-macro');cards.replaceChildren();
   for(const row of data.macro){const card=node('article',undefined,'research-fact');card.append(node('span',row.source==='FRED'?'공식 경제통계':'시장 가격·지수의 일별 관측','research-tag'),node('h3',row.name));
    const last=row.latest;card.append(node('strong',last?Number(last.value).toLocaleString('ko-KR',{maximumFractionDigits:4})+' '+row.unit:'수집 준비 중'),node('p',last?'관측일 '+last.observed_on:'아직 확인된 값이 없어요.'));
    if(last)card.append(node('p',deltaText(row.change,row.unit)),node('small',row.stale?'최근 수집이 오래됐어요. 최신성 확인이 필요해요.':'서로 다른 발표 주기의 자료예요. 관측일을 확인하세요.'));
    if(row.error)card.append(node('p',row.error,'research-error'));
    card.append(details('출처·수집 시각',[row.source+' · '+row.series,'처음 확인 '+stamp(last?.first_seen),'최근 확인 '+stamp(last?.last_seen),'이전 관측일 '+(row.previous_date||'없음'),'수치는 관측 사실이며 그 자체로 매수·매도 신호를 뜻하지 않아요.']),link('공급처에서 확인',row.url));cards.append(card);
   }
   const docs=el('research-documents');docs.replaceChildren();
   for(const row of data.documents){const item=node('li');item.append(link(row.title,row.url),node('small',(row.source==='dart'?'DART':'SEC EDGAR')+' · 발표 '+(row.published_at?stamp(row.published_at):row.published_on?row.published_on+' (날짜만 제공)':'정확한 시각 미제공')),details('수집 근거',['처음 확인 '+stamp(row.first_seen),'최근 확인 '+stamp(row.last_seen),'공시 제목만 수집한 항목이에요. 본문 확인 전 호재·악재를 판단하지 않아요.']));docs.append(item);}
   if(!data.documents.length)docs.append(node('li','현재 수집 범위에서 이 종목의 공시를 찾지 못했어요. 공시가 없다는 뜻은 아니에요.'));
   const status=el('research-sources');status.replaceChildren();
   status.append(node('p','OpenDART API '+(data.configured.dart?'키 연결됨':'미연결 · 제한된 공개 RSS 사용')+' / FRED '+(data.configured.fred?'키 연결됨':'미연결')+' / SEC '+(data.configured.sec?'수집 설정됨':'미연결 · 서버의 SEC_USER_AGENT 설정 필요')));
   for(const job of data.jobs)status.append(node('p',job.job+' · 최근 성공 '+stamp(job.last_success)+(job.error?' · '+job.error:'')));
   for(const text of data.limitations)status.append(node('p',text));
  }
  async function load(){const seq=++token,account=generation(),symbol=el('research-symbol').value;if(!symbol)return;const saved=cache.get(symbol);if(saved)render(saved);else{el('research-signal').hidden=true;el('research-price').replaceChildren();el('research-documents').replaceChildren();}el('research-status').textContent=saved?'이전에 확인한 자료를 표시하고 새 자료를 확인하고 있어요.':'저장된 근거를 불러오는 중이에요…';el('research-load').disabled=true;
   const started=Date.now(),timer=setInterval(()=>{if(seq===token&&account===generation()&&Date.now()-started>5000)el('research-status').textContent=(saved?'이전 자료를 유지하고 있어요. ':'')+'조회가 지연되고 있어요 · '+Math.floor((Date.now()-started)/1000)+'초 경과. 서버가 준비되면 다시 불러올 수 있어요.';},1000);
   try{const data=await fetchData(symbol);if(seq===token&&account===generation()){cache.set(symbol,data);render(data);loaded=true;}}
   catch(error){if(seq===token&&account===generation())el('research-status').textContent=(saved?'이전 자료를 표시하고 있어요. 갱신을 마치지 못했어요. ':'근거 조회를 마치지 못했어요. ')+error.message;}
   finally{clearInterval(timer);if(seq===token)el('research-load').disabled=false;}
  }
  panel.addEventListener('toggle',()=>{if(panel.open&&!loaded)void load();});el('research-load').onclick=()=>void load();el('research-symbol').onchange=()=>{loaded=false;void load();};
  el('research-signal-save').onclick=async()=>{if(!savePreference)return;const account=generation(),button=el('research-signal-save');button.disabled=true;
   try{const result=await savePreference(el('research-signal-push').checked);if(account===generation())el('research-signal-push-note').textContent=(result.enabled?'변화 알림 켜짐. ':'변화 알림 꺼짐. ')+result.note;}
   catch(error){if(account===generation())el('research-signal-push-note').textContent=error.message;}
   finally{button.disabled=false;}
  };
  function openSymbol(symbol){pendingSymbol=symbol;const select=el('research-symbol');if(!Array.from(select.options).some(o=>o.value===symbol))return;pendingSymbol='';select.value=symbol;loaded=false;const wasOpen=panel.open;panel.open=true;if(wasOpen)void load();}
  return {openSymbol,setStocks(stocks){const selected=el('research-symbol').value;el('research-symbol').replaceChildren(...stocks.map(s=>new Option(s.name+' · '+s.symbol,s.symbol)));if(stocks.some(s=>s.symbol===selected))el('research-symbol').value=selected;if(pendingSymbol)openSymbol(pendingSymbol);},reset(){token++;cache.clear();loaded=false;pendingSymbol='';panel.open=false;for(const id of ['research-price','research-macro','research-documents','research-sources','research-signal-summary','research-signal-cautions','research-signal-facts','research-signal-history','research-forward'])el(id).replaceChildren();for(const id of ['research-status','research-note','research-decision','research-reference','research-score','research-signal-date','research-coverage','research-method','research-signal-push-note'])el(id).textContent='';el('research-signal-push').checked=false;el('research-load').disabled=false;}};
 }
 const api={mount,safeUrl,deltaText,valueText,pct,forwardSummary};if(typeof module!=='undefined')module.exports=api;else root.ResearchEvidence=api;
})(typeof window==='undefined'?{}:window);
