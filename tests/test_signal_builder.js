const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const source=html.slice(html.indexOf('const signalFields='),html.indexOf('function updatePaperSelection(){'));
const nodes=new Map();const byId=id=>{if(!nodes.has(id))nodes.set(id,{value:'',checked:false});return nodes.get(id);};
let updates=0;
const context=vm.createContext({byId,selectedRuleSymbols:new Set(['005930']),updatePaperSelection:()=>{updates++;}});
vm.runInContext(source+';globalThis.apply=applySignalTemplate;globalThis.read=signalEditorInput;globalThis.build=paperInput;globalThis.reset=updatePaperModel;globalThis.make=buildSignalParams;',context);
context.reset();assert.equal(byId('paper-name').value,'');assert.equal(byId('signal-direction').value,'rise');
for(const [key,title,direction] of [['rise','상승 신호','rise'],['fall','하락 신호','fall'],['confirm','거래량 동반 상승','rise'],['long','긴 추세 확인','rise']]){
  context.apply(key);assert.equal(byId('paper-name').value,title);assert.equal(byId('signal-direction').value,direction);
  assert.equal(byId('paper-simulate').checked,false);
  const config=context.read();assert.equal(config.rsi.value,direction==='rise'?55:45);
  assert.equal(config.price_ma.enabled,key!=='long');assert.equal(config.ma_cross.enabled,key==='long');
  assert.equal(config.rsi.enabled,key==='confirm');assert.equal(config.volume.enabled,key==='confirm');
  const data=context.build();assert.equal(data.name,title);assert.equal(data.params[direction].enabled,true);
  assert.equal(data.params[direction==='rise'?'fall':'rise'].enabled,false);
}
context.apply('fall');byId('paper-name').value='내가 정한 알림';byId('signal-price_ma-period').value='21';
let data=context.build();assert.equal(data.name,'내가 정한 알림');assert.equal(data.params.fall.price_ma.period,21);assert.equal(data.params.rise.enabled,false);
byId('paper-simulate').checked=true;data=context.build();assert.equal(data.params.rise.enabled,true);assert.equal(data.params.fall.enabled,true);
data.params.rise.price_ma.period=99;assert.equal(data.params.fall.price_ma.period,21);
const form=html.slice(html.indexOf('<form id="paper-form"'),html.indexOf('<section id="paper-results"'));
assert.equal((form.match(/data-signal-range=/g)||[]).length,5);
assert.equal((html.match(/data-signal-template="/g)||[]).length,4);
assert.doesNotMatch(form,/rise-title|fall-title|data-signal-side/);
assert.doesNotMatch(form,/<div class="signal-control"[^>]*hidden/);
assert.match(form,/id="paper-name"/);assert.match(form,/id="signal-direction"/);assert.ok(updates>=6);
console.log('General alert editor: one title and five fixed sliders; templates fill title, direction, values and checks; custom edits and single-direction payload passed');
