const assert = require('node:assert/strict');
const {candidates} = require('../app/capture.js');
const catalog = [{symbol:'005930',name:'삼성전자'},{symbol:'TSLA',name:'테슬라'}];
// Actual OCR outputs from the same synthetic screenshot at original/enlarged sizes.
const original = '삼성전자 005930 평균 O17} 70000 수량 3\n테슬라 (1914) 평균 매수가 250.50 수량 2';
const enlarged = '삼성전자 005930 평균 매수가 70000 수량3\n테슬라 (SLA) 평균 매수가 25050 수량 2';
assert.equal(candidates(original,catalog)[0].average, '');
assert.deepEqual(candidates(original+'\n[보조 인식]\n'+enlarged,catalog), [
 {symbol:'005930',average:'70000',quantity:'3'},
 {symbol:'TSLA',average:'250.50',quantity:'2'}
]);
assert.equal(candidates('삼성전자 평가금액 70000 수량 3',catalog)[0].average, '');
assert.equal(candidates('삼성전자\n평균 매수가 70000\n수량 3',catalog)[0].average,'70000');
console.log('Capture candidates: missing-label recovery, original decimal preservation, no unlabelled price guesses passed');
