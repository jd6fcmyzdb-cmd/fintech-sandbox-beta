const assert=require('node:assert/strict');
const {safeUrl,deltaText}=require('../app/research.js');
const {valueText}=require('../app/research.js');
assert.match(valueText({current:12345,basis:'CFS',change_pp:0.3}),/현재: 12,345/);assert.match(valueText({basis:'CFS'}),/연결/);
assert.equal(safeUrl('javascript:alert(1)'),null);assert.equal(safeUrl('https://dart.fss.or.kr.evil.example/'),null);assert.equal(safeUrl('https://private:secret@dart.fss.or.kr/'),null);
assert.equal(safeUrl('https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261211000001'),'https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261211000001');
assert.match(deltaText('0.25','%'),/\+0.25%p/);assert.match(deltaText('-5','원\/달러'),/-5/);assert.match(deltaText(null,'%'),/이전 관측 없음/);
const {comparisonAt}=require('../app/rule_replay.js');
const data={points:[{account:{return_pct:'0'},buy_hold:{return_pct:'0',max_drawdown_pct:'0'}},{account:{return_pct:'10'},buy_hold:{return_pct:'20',max_drawdown_pct:'-5'}}]};
assert.deepEqual(comparisonAt(data,0),{strategy:0,hold:0,difference:0,drawdown:0});assert.deepEqual(comparisonAt(data,1),{strategy:10,hold:20,difference:-10,drawdown:-5});assert.equal(comparisonAt({points:[{}]},0),null);
console.log('Evidence links reject injected/credential URLs; rate deltas use percentage points; benchmark follows current replay position');

const {pct,forwardSummary}=require('../app/research.js');
assert.equal(pct(null),'평가 대기');assert.equal(pct(0),'0%');assert.equal(pct(-5),'-5%');assert.equal(pct(2,'%p'),'+2%p');assert.match(forwardSummary({total:0}),/아직/);assert.match(forwardSummary({total:3}),/3건/);
