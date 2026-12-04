const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const pure=html.slice(html.indexOf('const paperNames='),html.indexOf('function applySignalTemplate('));
const context=vm.createContext({});
vm.runInContext(pure+';globalThis.preset=signalPreset;globalThis.summary=signalSummary;',context);
for(const side of ['rise','fall']){
  const basic=context.preset(side,'trend'),confirm=context.preset(side,'confirm'),long=context.preset(side,'long');
  assert.equal(basic.price_ma.period,20);assert.equal(basic.price_ma.enabled,true);
  assert.equal(basic.rsi.enabled,false);assert.equal(basic.rsi.value,side==='rise'?55:45);
  assert.equal(confirm.rsi.enabled,true);assert.equal(confirm.volume.enabled,true);assert.equal(confirm.volume.ratio,1.5);
  assert.equal(long.ma_cross.enabled,true);assert.equal(long.price_ma.enabled,false);
  assert.equal(long.ma_cross.fast,50);assert.equal(long.ma_cross.slow,200);
  basic.rsi.value=1;assert.equal(context.preset(side,'trend').rsi.value,side==='rise'?55:45);
  assert.match(context.summary(confirm,side),/그리고/);
}
assert.match(context.summary(context.preset('rise'),'rise'),/위/);
assert.match(context.summary(context.preset('fall'),'fall'),/아래/);
const form=html.slice(html.indexOf('<form id="paper-form"'),html.indexOf('<section id="paper-results"'));
assert.equal((form.match(/data-signal-range=/g)||[]).length,10);
assert.equal((form.match(/data-signal-template=/g)||[]).length,6);
assert.doesNotMatch(form,/<div class="signal-control"[^>]*hidden/);
assert.doesNotMatch(form,/id="paper-model"|id="paper-a"|id="paper-b"/);
assert.match(form,/id="paper-simulate" type="checkbox">/); // Alerts are default; simulation is opt-in.
assert.match(html,/model:'signals',params:\{rise:signalSideInput\('rise'\),fall:signalSideInput\('fall'\)\}/);
console.log('Signal builder: ten persistent sliders, independent rising/falling settings, three small presets per side, alerts default and simulation optional passed');
