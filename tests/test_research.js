const assert=require('node:assert/strict');
const {safeUrl,deltaText}=require('../app/research.js');
assert.equal(safeUrl('javascript:alert(1)'),null);assert.equal(safeUrl('https://dart.fss.or.kr.evil.example/'),null);assert.equal(safeUrl('https://private:secret@dart.fss.or.kr/'),null);
assert.equal(safeUrl('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261211000001'),'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261211000001');
assert.match(deltaText('0.25','%'),/\+0.25%p/);assert.match(deltaText('-5','원\/달러'),/-5/);assert.match(deltaText(null,'%'),/이전 관측 없음/);
const {comparisonAt}=require('../app/rule_replay.js');
const data={points:[{account:{return_pct:'0'},buy_hold:{return_pct:'0',max_drawdown_pct:'0'}},{account:{return_pct:'10'},buy_hold:{return_pct:'20',max_drawdown_pct:'-5'}}]};
assert.deepEqual(comparisonAt(data,0),{strategy:0,hold:0,difference:0,drawdown:0});assert.deepEqual(comparisonAt(data,1),{strategy:10,hold:20,difference:-10,drawdown:-5});assert.equal(comparisonAt({points:[{}]},0),null);
console.log('Evidence links reject injected/credential URLs; rate deltas use percentage points; benchmark follows current replay position');
