const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
async function push(fetch, malformed=false, url=undefined) {
  const handlers={}, shown=[];
  const context={self:{addEventListener:(name,fn)=>handlers[name]=fn,
    registration:{showNotification:async(title,options)=>shown.push({title,...options})}},
    fetch, AbortController, setTimeout, clearTimeout};
  vm.runInNewContext(fs.readFileSync('app/sw.js','utf8'),context);
  let work;
  handlers.push({data:{json:()=>{if(malformed)throw Error('bad json');return {account:'alice',title:'private title',body:'private holdings',tag:'fixture',url};}},waitUntil:p=>work=p});
  await work;
  return shown;
}
async function click(url, existing=true) {
  const handlers={}, destinations=[];
  const window={url:'https://fixture.example/#alerts',navigate:async target=>destinations.push(target),focus:async()=>{}};
  const context={URL,self:{location:{origin:'https://fixture.example'},addEventListener:(name,fn)=>handlers[name]=fn,
    clients:{matchAll:async()=>existing?[window]:[],openWindow:async target=>destinations.push(target)}}};
  vm.runInNewContext(fs.readFileSync('app/sw.js','utf8'),context);
  let work;
  handlers.notificationclick({notification:{data:{url},close:()=>{}},waitUntil:p=>work=p});
  await work;
  return destinations[0];
}
(async()=>{
  const own=await push(async()=>({ok:true,json:async()=>({username:'alice'})}));
  assert.equal(own[0].body,'private holdings');
  assert.equal((await push(async()=>({ok:true,json:async()=>({username:'alice'})}),false,'/#strategy'))[0].data.url,'/#strategy');
  assert.equal((await push(async()=>({ok:true,json:async()=>({username:'alice'})}),false,'/#strategy/42'))[0].data.url,'/#strategy/42');
  assert.equal(await click('/#strategy/42'),'/#strategy/42');
  assert.equal(await click('/#strategy/42',false),'/#strategy/42');
  assert.equal(await click('/#market'),'/#market');
  assert.equal(await click('/#research/005930'),'/#research/005930');
  assert.equal(await click('/#research/BRK.B'),'/#research/BRK.B');
  assert.equal(await click('/#research/../alerts'),'/#alerts');
  for(const invalid of ['https://evil.example/','/#strategy/0','/#strategy/01','/#strategy/../alerts','/#strategy/9999999999999999'])
    assert.equal(await click(invalid),'/#alerts');
  assert.equal((await push(async()=>({ok:true,json:async()=>({username:'alice'})}),false,'https://evil.example/'))[0].data.url,'/#alerts');
  const other=await push(async()=>({ok:true,json:async()=>({username:'bob'})}));
  assert.equal(other.length,0);
  const expired=await push(async()=>({ok:true,json:async()=>({username:null})}));
  assert.equal(expired.length,0);
  const unavailable=await push(async()=>({ok:false}));
  assert.equal(unavailable.length,1);
  assert.ok(!JSON.stringify(unavailable).includes('private'));
  const offline=await push(async()=>{throw Error('offline');});
  assert.equal(offline[0].data.url,'/#alerts');
  assert.equal((await push(()=>{},true)).length,0);
  console.log('Service worker: own account, account switch, expired login, offline and server failure passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
