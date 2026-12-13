const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const code=html.slice(html.indexOf('function setupJourney('),html.indexOf('function render()'));
const context=vm.createContext({});vm.runInContext(code+';globalThis.journey=setupJourney;',context);
const data={holdings:[],rules:[],push:{subscribed:false},paper:{}};
assert.equal(context.journey(data).target,'add-draft');
data.holdings=[{symbol:'005930'}];assert.equal(context.journey(data).view,'rules');
data.rules=[{enabled:0}];let result=context.journey(data);assert.equal(result.steps[1],true);assert.equal(result.target,'enable');
data.push.subscribed=true;assert.equal(context.journey(data).target,'push-test');
data.push.last_test={status:'accepted',confirmed_at:0};assert.equal(context.journey(data).received,false);assert.equal(context.journey(data).target,'confirm-push-test');
data.push.last_test.confirmed_at=123;result=context.journey(data);assert.equal(result.received,true);assert.equal(result.view,'rules'); // Fulfilled rules need a new rule, not repeat onboarding.
data.rules[0].enabled=1;assert.equal(context.journey(data).target,'alerts-title');
assert.equal(context.journey(data,'denied').received,false);
data.push.recovery_required=true;assert.equal(context.journey(data).received,false);data.push.recovery_required=false;
data.push.last_test.status='failed';assert.equal(context.journey(data).received,false);data.push.last_test.status='accepted';
data.monitoring={push:{healthy:false}};assert.match(context.journey(data).copy,/복구/);
assert.equal(data.rules[0].enabled,1);assert.equal(data.push.last_test.confirmed_at,123); // Guidance never confirms receipt or changes a rule.

// Guided stock -> rule transition must be defined and handle 1-stock vs multi-stock cleanly.
const guidedCode=html.slice(html.indexOf('function startGuidedRule('),html.indexOf('function showStockHub('));
const log=[];
const guidedCtx=vm.createContext({
  state:{holdings:[{symbol:'005930'}]},
  selectedRuleSymbols:new Set(),
  setRuleMode:(m,w)=>log.push(['mode',m,w]),
  setView:(v,f)=>log.push(['view',v,f]),
  updatePaperModel:()=>log.push(['reset']),
  syncRuleStocks:()=>log.push(['sync',[...guidedCtx.selectedRuleSymbols]]),
  wizardGoto:stage=>log.push(['goto',stage]),
  wizardFocus:()=>log.push(['focus'])
});
vm.runInContext(guidedCode+';globalThis.start=startGuidedRule;',guidedCtx);
guidedCtx.start();
assert.deepEqual([...guidedCtx.selectedRuleSymbols],['005930']);
assert.ok(log.some(e=>e[0]==='goto'&&e[1]==='purpose'));
log.length=0;guidedCtx.state={holdings:[{symbol:'005930'},{symbol:'AAPL'}]};guidedCtx.selectedRuleSymbols=new Set();
guidedCtx.start();
assert.equal(guidedCtx.selectedRuleSymbols.size,0);
assert.ok(log.some(e=>e[0]==='focus'));
log.length=0;guidedCtx.start('AAPL');
assert.deepEqual([...guidedCtx.selectedRuleSymbols],['AAPL']);
assert.ok(log.some(e=>e[0]==='goto'&&e[1]==='purpose'));

// Plain summary exposes concrete indicator names/thresholds; push checklist and simulation callout exist.
const summaryCtx=vm.createContext({});
vm.runInContext(html.slice(html.indexOf('function plainTradeSummary('),html.indexOf('function paperModeRecords('))+';globalThis.summary=plainTradeSummary;',summaryCtx);
const trendText=summaryCtx.summary({enabled:true,direction:'rise',parts:1,price_ma:{enabled:true,period:20},ma_cross:{enabled:true,fast:20,slow:60},rsi:{enabled:true,value:55},volume:{enabled:false,ratio:1.5},adx:{enabled:true,value:25},returns:{enabled:false}});
assert.match(trendText,/20일 평균선\(SMA\) 위/);assert.match(trendText,/RSI\(14\) 55점 이상/);assert.match(trendText,/ADX\(14\) 25점 이상/);
assert.match(html,/id="push-checklist"/);assert.match(html,/id="replay-mode-callout"/);assert.match(html,/class="presentation-diff-note"/);
console.log('Setup journey: registration, guided rule transition, concrete summaries, push checklist, simulation callout and unhealthy workers passed');
