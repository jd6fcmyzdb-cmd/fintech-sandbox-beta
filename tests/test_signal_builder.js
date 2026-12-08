const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const source=html.slice(html.indexOf('const signalFields='),html.indexOf('function updatePaperSelection(){'));
const nodes=new Map();const byId=id=>{if(!nodes.has(id))nodes.set(id,{value:'',checked:false,setAttribute(key,value){this[key]=value;}});return nodes.get(id);};
let updates=0;
const context=vm.createContext({byId,selectedRuleSymbols:new Set(['005930']),updatePaperSelection:()=>{updates++;}});
vm.runInContext(source+';globalThis.apply=applyTradeTemplate;globalThis.build=paperInput;globalThis.reset=updatePaperModel;globalThis.switchSide=switchTradeSide;',context);
context.reset();assert.equal(byId('paper-name').value,'');let data=context.build();
assert.equal(data.model,'trade_rule');assert.equal(data.simulate,false);assert.equal(data.symbols.length,1);
assert.equal(data.params.buy.enabled,false);assert.equal(data.params.sell.enabled,false);
context.apply('trend');assert.equal(context.build().params.buy.enabled,false); // Explicit side choice first.
for(const key of ['trend','downtrend','rsi','average','volume']){
 context.reset();context.switchSide('buy');context.apply(key);data=context.build();
 assert.equal(data.params.buy.enabled,true);assert.equal(data.params.sell.enabled,false);
 const savedBuy=JSON.stringify(data.params.buy);context.switchSide('sell');context.apply(key);data=context.build();
 assert.equal(JSON.stringify(data.params.buy),savedBuy);assert.equal(data.params.sell.enabled,true);
 const buyDirection=key==='downtrend'||key==='rsi'?'fall':'rise',sellDirection=key==='trend'?'rise':key==='rsi'?'rise':'fall';
 assert.equal(data.params.buy.direction,buyDirection);assert.equal(data.params.sell.direction,sellDirection);
 for(const side of ['buy','sell']){
  const c=data.params[side];assert.equal(c.rsi.enabled,key!=='average');assert.equal(c.adx.enabled,['trend','downtrend','volume'].includes(key));
  assert.equal(c.rsi.value,key==='rsi'?(side==='buy'?30:70):(c.direction==='rise'?55:45));assert.equal(c.volume.enabled,key==='volume');
 }
}
context.reset();context.switchSide('buy');context.apply('trend');const rise=JSON.stringify(context.build().params);
context.apply('downtrend');assert.notEqual(JSON.stringify(context.build().params),rise);
context.reset();context.switchSide('buy');context.apply('rsi');byId('paper-name').value='내 매수 매도 규칙';byId('signal-rsi-value').value='38';context.switchSide('sell');context.apply('rsi');
assert.equal(Number(byId('signal-rsi-value').value),70);byId('signal-rsi-value').value='79';context.switchSide('buy');
assert.equal(Number(byId('signal-rsi-value').value),38);data=context.build();
assert.equal(data.name,'내 매수 매도 규칙');assert.equal(data.params.buy.rsi.value,38);assert.equal(data.params.sell.rsi.value,79);
data.params.buy.rsi.value=1;assert.equal(context.build().params.buy.rsi.value,38);
byId('return-use').checked=true;byId('return-profit').value='12.3';byId('return-loss').value='4.2';data=context.build();assert.equal(data.params.sell.returns.enabled,true);assert.equal(data.params.buy.returns.enabled,false);assert.equal(data.params.sell.returns.take_profit,12.3);context.switchSide('sell');assert.equal(Number(byId('return-profit').value),12.3);context.switchSide('buy');assert.equal(Number(byId('return-loss').value),4.2);assert.equal(context.build().params.sell.returns.enabled,true);
const form=html.slice(html.indexOf('<form id="paper-form"'),html.indexOf('</form>',html.indexOf('<form id="paper-form"')));
assert.equal((form.match(/data-signal-range=/g)||[]).length,6);
assert.equal((html.match(/data-trade-template="/g)||[]).length,5);
assert.equal((html.match(/data-trade-side="/g)||[]).length,2);
assert.doesNotMatch(form,/paper-simulate|data-signal-side/);assert.match(form,/단기 SMA/);assert.match(form,/장기 SMA/);assert.match(form,/ADX · DI/);
assert.match(html,/id="simulation-form"/);assert.match(html,/paper\/simulate-rule/);
const ordinary=html.slice(html.indexOf('const rulePresets ='),html.indexOf('function renderRuleStocks()'));
const presetContext=vm.createContext({});vm.runInContext(ordinary+';globalThis.presets=rulePresets;',presetContext);
const expected=[['rsi','le',30],['rsi','ge',70],['volume','ge',2]];
presetContext.presets.forEach((preset,i)=>{const c=preset.config.conditions[0];assert.deepEqual([c.metric,c.op,c.value],expected[i]);assert.ok(preset.basis.length>20);});
const groupSource=html.slice(html.indexOf('function groupRegisteredRules('),html.indexOf('function renderAlertHistory()'));
const groups=vm.createContext({});vm.runInContext(groupSource+';globalThis.group=groupRegisteredRules;',groups);
let grouped=groups.group([{id:1,group_id:'one',symbol:'AAPL'},{id:2,group_id:'one',symbol:'MSFT'},{id:3,group_id:'two',symbol:'AMD'}]);
assert.equal(grouped.length,2);assert.equal(grouped[0].rows.length,2);
grouped=groups.group([{id:1,created:100,kind:'above',value:'100',mode:'market'},{id:2,created:100,kind:'above',value:'100',mode:'market'},{id:3,created:101,kind:'above',value:'100',mode:'market'}]);
assert.equal(grouped.length,2);assert.equal(grouped[0].rows.length,2);assert.ok(updates>5);
console.log('Buy/sell editor: independent sides, paired presets, immutable payloads, saved-rule simulator import, ordinary presets and batch grouping passed');

const priceContext=vm.createContext({});vm.runInContext(html.slice(html.indexOf('function returnPrices('),html.indexOf('function referenceAverage('))+';globalThis.prices=returnPrices;',priceContext);
assert.ok(Math.abs(priceContext.prices(100000,10,5).profit-110000)<1e-8);assert.equal(priceContext.prices(100000,10,5).loss,95000);assert.ok(Math.abs(priceContext.prices(200,10,5).profit-220)<1e-8);assert.equal(priceContext.prices(200,10,5).loss,190);assert.equal(priceContext.prices(null,10,5),null);
assert.match(html, /id="trade-symbol"/);assert.doesNotMatch(html,/data-select-stocks="/);

// Account-private saved templates are real buttons in the same preset row, with safe text rendering.
assert.match(html, /id="personal-template-buttons"/);
assert.doesNotMatch(html,/id="custom-template-select"|id="custom-template-load"/);
const personalNodes=new Map();const personalById=id=>{if(!personalNodes.has(id))personalNodes.set(id,{dataset:{},setAttribute(){},focus(){},scrollIntoView(){},replaceChildren(...children){this.children=children;},querySelectorAll(){return this.children || [];}});return personalNodes.get(id);};
const savedParams=JSON.parse(rise),templateState={paper:{templates:[{id:'mine-1',name:'<img src=x> 내 룰',params:savedParams}]}};
const personalContext=vm.createContext({status:()=>{},byId:personalById,state:templateState,accountGeneration:1,selectedRuleSymbols:new Set(),document:{createElement(){return {dataset:{}};}},updatePaperSelection(){}});
vm.runInContext(source+';globalThis.render=updateCustomTemplates;globalThis.draft=()=>tradeDraft;globalThis.reset=updatePaperModel;globalThis.choose=switchTradeSide;',personalContext);
personalContext.reset();personalContext.choose('buy');personalContext.render();let buttons=personalById('personal-template-buttons').children;
assert.equal(buttons.length,1);assert.equal(buttons[0].textContent,'<img src=x> 내 룰');assert.equal(buttons[0].dataset.personalTemplate,'mine-1');
buttons[0].onclick();assert.ok(personalById('paper-name').value.includes('<img src=x> 내 룰'));assert.deepEqual(JSON.parse(JSON.stringify(personalContext.draft().buy)),savedParams.buy);
assert.equal(personalContext.draft().sell.enabled,false);
personalContext.draft().buy.rsi.value=99;assert.equal(savedParams.buy.rsi.value,55);
templateState.paper.templates=[];personalContext.render();assert.equal(personalById('personal-template-buttons').children.length,0);
console.log('Independent per-side templates and account-private safe template buttons passed');

const visibilityNodes=new Map(),visibilityById=id=>{if(!visibilityNodes.has(id))visibilityNodes.set(id,{hidden:false,checked:false,textContent:''});return visibilityNodes.get(id);};
const visibilityContext=vm.createContext({byId:visibilityById,signalFields:{price_ma:[],rsi:[],ma_cross:[],volume:[],adx:[]}});
vm.runInContext(html.slice(html.indexOf('function updateMetricVisibility('),html.indexOf('function updatePaperSelection(){'))+';globalThis.show=updateMetricVisibility;',visibilityContext);
const selection={price_ma:{enabled:true},rsi:{enabled:true},ma_cross:{enabled:false},volume:{enabled:true},adx:{enabled:false}};
visibilityContext.show(selection);
assert.equal([...visibilityNodes.entries()].filter(([id,node])=>id.endsWith('-card')&&!node.hidden).length,3);
assert.equal(visibilityById('signal-ma_cross-card').hidden,true);assert.equal(visibilityById('reference-average-control').hidden,true);
selection.rsi.enabled=false;visibilityContext.show(selection);assert.equal(visibilityById('signal-rsi-card').hidden,true);
for(const value of Object.values(selection))value.enabled=false;visibilityContext.show(selection);assert.equal(visibilityById('signal-selection-empty').hidden,false);
visibilityById('return-use').checked=true;visibilityContext.show(selection);assert.equal(visibilityById('reference-average-control').hidden,false);assert.equal(visibilityById('return-controls').hidden,false);
assert.match(html,/id="signal-metric-picker"/);assert.match(html,/基本|기본값 · 내 평균 매수가/);
console.log('Metric picker: selected-only cards, removal, empty state, and dependent average controls passed');

assert.match(html,/<section id="trade-advanced"/);
assert.doesNotMatch(html,/<details id="trade-advanced"|어떤 상태를 확인할까요/);
assert.match(html,/<label id="wizard-direction" hidden/); // Saved preset direction remains intact without a redundant global question.

context.apply('rsi');byId('trade-parts').value='3';context.switchSide('sell');byId('trade-parts').value='2';context.switchSide('buy');
assert.equal(Number(byId('trade-parts').value),3);assert.equal(context.build().params.sell.parts,2);
assert.doesNotMatch(html,/aria-pressed',String\(data.strategy\?\.id===strategy.id\)/);
assert.match(html,/설정 확인·수정/);assert.match(html,/single-monitored-stock/);

assert.match(html,/selectedRuleSymbols=new Set\(symbols\);syncRuleStocks\(\);/);

assert.doesNotMatch(html,/trade-required-dialog|requireBothTradeSides/);

context.reset();context.switchSide('buy');context.apply('rsi');assert.match(context.build().name,/RSI 30 이하/);
context.switchSide('sell');context.apply('rsi');assert.match(context.build().name,/RSI 70 이상/);
console.log('Side-specific template titles describe the actual applied RSI threshold');

const wizardContext=vm.createContext({tradeEdit:null});vm.runInContext(html.slice(html.indexOf('function wizardPath('),html.indexOf('function wizardFocus('))+';globalThis.path=wizardPath;',wizardContext);
assert.deepEqual(Array.from(wizardContext.path('buy')),['stocks','purpose','buy-template','buy-edit','review']);
assert.deepEqual(Array.from(wizardContext.path('sell')),['stocks','purpose','sell-template','sell-edit','review']);
assert.deepEqual(Array.from(wizardContext.path('both')),['stocks','purpose','buy-template','buy-edit','sell-template','sell-edit','review']);
console.log('Wizard paths: buy, sell and paired sequential editing preserve distinct steps');
wizardContext.tradeEdit={id:1};assert.deepEqual(Array.from(wizardContext.path('both')),['buy-edit','sell-edit','review']);
