const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8'),source=html.slice(html.indexOf('async function api('),html.indexOf('async function apiOnce('));
function fixture(apiOnce){const delays=[],node={dataset:{}},ctx=vm.createContext({apiOnce,accountGeneration:1,Date,Math,byId:id=>id==='status'?node:null,status(){delete node.dataset.busyOwner;},setInterval:()=>1,clearInterval(){},setTimeout:(fn,delay)=>{delays.push(delay);fn();}});vm.runInContext(source+';globalThis.run=api;',ctx);return {ctx,delays,node};}
const busy=code=>Object.assign(new Error('busy'),{httpStatus:code==='PORTFOLIO_BUSY'?503:429,code,retryAfter:3});
(async()=>{
 for(const code of ['COMPUTE_BUSY','PORTFOLIO_BUSY']){let calls=0;const item=fixture(async()=>{if(calls++<2)throw busy(code);return {ok:true};});assert.equal((await item.ctx.run('paper/draft-replay',{})).ok,true);assert.equal(calls,3);assert.ok(item.delays.every(d=>d>=3000&&d<5500));assert.equal(item.node.dataset.busyOwner,undefined);}
 for(const error of [busy('AUTH_BUSY'),Object.assign(new Error('quota'),{httpStatus:429,code:'AI_LIMIT'}),Object.assign(new Error('limit'),{httpStatus:429}),new Error('network')]){let calls=0;const item=fixture(async()=>{calls++;throw error;});await assert.rejects(()=>item.ctx.run('paper/start',{}));assert.equal(calls,1);}
 let calls=0,item=fixture(async()=>{calls++;throw busy('AI_BUSY');});await assert.rejects(()=>item.ctx.run('capture-image',{}));assert.equal(calls,4);
 calls=0;let active=true;item=fixture(async()=>{calls++;active=false;throw busy('COMPUTE_BUSY');});await assert.rejects(()=>item.ctx.run('paper/draft-replay',{}, {},{active:()=>active}));assert.equal(calls,1);
 calls=0;item=fixture(async()=>{calls++;item.ctx.accountGeneration=2;throw busy('PORTFOLIO_BUSY');});await assert.rejects(()=>item.ctx.run('state'));assert.equal(calls,1);
 console.log('Resource retry: bounded busy waits, no quota/network/write replay, modal/account cancellation passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
