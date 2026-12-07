const assert=require('node:assert/strict');
const {create}=require('../app/usage.js');
(async()=>{
  let now=0,serial=0,fail=true;const sent=[];
  const tracker=create(async event=>{sent.push(event.id);if(fail)throw Error('offline');},()=>now,()=>String(++serial));
  await tracker.visit('owner');fail=false;await tracker.retry('owner');
  assert.deepEqual(sent,['1','1'],'network retries keep the deduplication ID');
  await tracker.retry('owner');await tracker.visit('owner');
  assert.equal(sent.length,2,'polling and a short foreground return do not add opens');
  tracker.hide('owner');now=31*60*1000;await tracker.visit('owner');assert.deepEqual(sent,['1','1','2']);
  await tracker.visit('other');assert.equal(sent.at(-1),'3','account visits stay separate');
  await tracker.visit(null);assert.equal(sent.length,4);
  console.log('Usage visit deduplication and foreground tests passed');
})().catch(error=>{console.error(error);process.exit(1);});
