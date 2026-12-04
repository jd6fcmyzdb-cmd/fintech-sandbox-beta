const assert=require('node:assert/strict'),fs=require('node:fs');
const {autoCorrect}=require('../app/capture.js');
const catalog=[{symbol:'AMD',name:'AMD',aliases:[]},{symbol:'NVDA',name:'엔비디아',aliases:['NVIDIA']}];
const text='계좌 123456789\nAMD 9,999,000원\n11주 300,000원(10%)\n겐비디아 2,000,000원';
const quota={enabled:true,capacity_available:true,remaining:3,daily_exempt:false};
(async()=>{
  let calls=0;
  const correct=async fragments=>{
    calls++;assert.deepEqual(fragments,['AMD','겐비디아']);
    return {rows:[{symbol:'NVDA',quantity:'999',average:'888'},{symbol:'UNLISTED'}],uncertain:[],quota:{...quota,remaining:2}};
  };
  const result=await autoCorrect({text,catalog,quota,consent:true,correct});
  assert.equal(result.mode,'ai');assert.deepEqual(result.rows,[{symbol:'AMD'},{symbol:'NVDA'}]);assert.equal(calls,1);
  for(const remaining of [3,2,1]){
    assert.equal((await autoCorrect({text,catalog,quota:{...quota,remaining},consent:true,correct})).mode,'ai');
  }
  const spent=await autoCorrect({text,catalog,quota:{...quota,remaining:0},consent:true,correct});
  assert.equal(spent.mode,'ocr');assert.equal(spent.reason,'limit');assert.deepEqual(spent.rows,[{symbol:'AMD'}]);
  const before=calls;
  assert.equal((await autoCorrect({text,catalog,quota,consent:false,correct})).reason,'consent');
  assert.equal((await autoCorrect({text,catalog,quota:{...quota,capacity_available:false},consent:true,correct})).reason,'capacity');
  assert.equal((await autoCorrect({text,catalog,quota:null,consent:true,correct})).reason,'unavailable');
  assert.equal((await autoCorrect({text:'계좌 123456789\n평가금액 100000원',catalog,quota,consent:true,correct})).reason,'empty');
  assert.equal(calls,before);
  assert.equal((await autoCorrect({text,catalog,quota:{...quota,remaining:null,daily_exempt:true},consent:true,correct})).mode,'ai');
  let attempts=0;
  const failure=await autoCorrect({text,catalog,quota,consent:true,correct:async()=>{attempts++;throw Error('provider 503');}});
  assert.equal(failure.reason,'failed');assert.equal(attempts,1);assert.deepEqual(failure.rows,[{symbol:'AMD'}]);
  let current=true;
  const stale=await autoCorrect({text,catalog,quota,consent:true,isCurrent:()=>current,correct:async()=>{current=false;return {rows:[{symbol:'NVDA'}]};}});
  assert.equal(stale.stale,true);assert.equal(stale.rows,undefined);
  const html=fs.readFileSync('app/index.html','utf8');
  assert.doesNotMatch(html,/id="ai-analyze"|id="ai-import"|id="ai-review-confirm"/);
  assert.match(html,/await api\('capture-quota'\)/);
  assert.match(html,/capture-ai-consent:gemini-names-v1:/);
  assert.match(html,/loadCaptureConsent\(username\)/);
  console.log('Automatic capture: first three use AI, exhausted/disabled/declined stay OCR, server failures keep OCR, privacy and stale-account protection passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
