const assert=require('node:assert/strict');
const {lineValues,eventPoints}=require('../app/charts.js');
const rows=[{day:'2026-12-01',price:'100',rsi:30},{day:'2026-12-02',price:'120',rsi:40},{day:'2026-12-03',price:'140',rsi:null}];
assert.deepEqual(lineValues({value:'90'},rows),[90,90,90]);
assert.deepEqual(lineValues({period:2},rows),[null,110,130]);
const events=[{id:'actual',day:'2026-12-02',price:'125',metrics:{rsi:35}},{id:'fill',day:'2026-12-02',price:'126'},{id:'outside',day:'2026-11-01',price:'1'},{id:'missing',day:'2026-12-03'}];
const price=eventPoints(events,rows,'price');assert.equal(price[0].value,'125');assert.equal(price[0].dailyAnchor,false);assert.equal(price.length,3);
const rsi=eventPoints(events,rows,'rsi');assert.equal(rsi[0].value,35);assert.equal(rsi[0].dailyAnchor,false);assert.equal(rsi[1].value,40);assert.equal(rsi[1].dailyAnchor,true);assert.equal(rsi.length,2);
console.log('Chart overlays: current thresholds, trailing-only SMA, exact event prices, daily fallback and missing data passed');
