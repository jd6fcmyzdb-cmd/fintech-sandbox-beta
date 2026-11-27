const assert = require('node:assert/strict');
const {restore} = require('../app/push_recovery.js');
(async () => {
  let sends = 0;
  const key = Uint8Array.from([4,1,2]);
  const subscription = {options:{applicationServerKey:key.buffer}, toJSON:()=>({endpoint:'fixture'})};
  const registration = {pushManager:{getSubscription:async()=>subscription,
    subscribe:()=>{throw Error('Automatic recovery must not create subscriptions');}}};
  assert.equal(await restore(null, 'BAEC', ()=>sends++), 'missing');
  assert.equal(await restore(registration, 'BAED', ()=>sends++), 'key_changed');
  assert.equal(sends,0);
  assert.equal(await restore(registration, 'BAEC', data=>{assert.equal(data.endpoint,'fixture'); sends++;}), 'synced');
  assert.equal(sends,1);
  await assert.rejects(restore(registration, 'BAEC', ()=>Promise.reject(Error('offline'))), /offline/);
  console.log('Push recovery: existing permission/subscription only, key mismatch, offline recovery passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
