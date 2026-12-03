const assert = require('node:assert/strict');
const {estimateAverage, displayEstimate, financialHint, mergeDraft} = require('../app/capture.js');
const base = {valuation:'1000000',profit:'200000',rate:'25',quantity:'2',currency:'KRW',nativeCurrency:'KRW',exchangeRate:''};
assert.equal(estimateAverage(base).nativeAverage,400000);
assert.equal(estimateAverage({...base,valuation:'800000',profit:'-200000',rate:'-20'}).nativeAverage,500000);
assert.equal(estimateAverage({...base,profit:'',rate:'25'}).nativeAverage,400000);
assert.equal(estimateAverage({...base,profit:'0',rate:'0'}).nativeAverage,500000);
const foreign = estimateAverage({...base,nativeCurrency:'USD'});
assert.equal(foreign.nativeAverage,null);
assert.equal(foreign.perShare,400000);
assert.equal(estimateAverage({...base,nativeCurrency:'USD',exchangeRate:'1000'}).nativeAverage,400);
assert.equal(estimateAverage({...base,currency:'USD',nativeCurrency:'KRW',exchangeRate:'1000'}).nativeAverage,400000000);
assert.deepEqual(displayEstimate({...base,nativeCurrency:'USD'}),{average:'400000',average_currency:'KRW',average_estimated:true});
assert.deepEqual(displayEstimate({...base,valuation:'800',profit:'-200',rate:'-20',currency:'USD'}),{average:'500',average_currency:'USD',average_estimated:true});
assert.equal(displayEstimate({valuation:'2368000',profit:'1581966',quantity:'2',currency:'KRW'}).average,'393017');
assert.throws(()=>displayEstimate({...base,quantity:''}));
for (const change of [{quantity:'0'},{quantity:''},{profit:'1000000'},{rate:'-100'},
  {rate:'10'},{valuation:'NaN'},{nativeCurrency:'EUR'}, {nativeCurrency:'USD',exchangeRate:'-1'}]) {
  assert.throws(()=>estimateAverage({...base,...change}));
}
const text = 'SK하이닉스        1.000,000원\n2주          200,000원(25.00%)\n삼성SDI         800,000원\n4주       -200,000원(-20.00%)';
assert.deepEqual(financialHint(text,['SK하이닉스']),{valuation:'1000000',currency:'KRW',quantity:'2',profit:'200000',rate:'25.00'});
assert.deepEqual(financialHint(text,['삼성SDI']),{valuation:'800000',currency:'KRW',quantity:'4',profit:'-200000',rate:'-20.00'});
assert.deepEqual(financialHint('AMD 1,000원\nTSMC(ADR) 9,000원\n9주 2,000원(28.57%)',['AMD']),{valuation:'1000',currency:'KRW'});
assert.deepEqual(financialHint('AMD 1,000?\n9주 2,000원(28.57%)',['AMD']),{});
assert.deepEqual(financialHint('AMD US$100.50\n2주 US$20.50(25.63%)',['AMD']),{valuation:'100.50',currency:'USD',quantity:'2',profit:'20.50',rate:'25.63'});
assert.deepEqual(financialHint('AMD 12,34원',['AMD']),{});
assert.deepEqual(financialHint('AMD 1000.50원',['AMD']),{});
// A new screenshot's explicit share count wins; incomplete OCR must not erase known values.
const registered = {symbol:'000660',average:'400000',quantity:'2'};
const emptyCapture = {symbol:'000660',average:'',quantity:''};
assert.deepEqual(mergeDraft(emptyCapture,registered,{quantity:'3'}),{
  draft:{symbol:'000660',average:'400000',quantity:'3'},retained:['average']});
assert.deepEqual(mergeDraft(emptyCapture,registered),{draft:registered,retained:['average','quantity']});
assert.equal(mergeDraft({...emptyCapture,quantity:'4'},registered,{quantity:'3'}).draft.quantity,'4');
assert.equal(mergeDraft(emptyCapture,{...registered,symbol:'NVDA'}).draft.quantity,'');
assert.equal(emptyCapture.quantity,'');
console.log('Average estimate math, currency and OCR hint checks passed');

assert.deepEqual(mergeDraft({}, undefined), {draft:{},retained:[]});
