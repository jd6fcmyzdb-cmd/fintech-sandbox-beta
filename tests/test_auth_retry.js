const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8'),source=html.slice(html.indexOf('async function authenticateWithRetry('),html.indexOf('async function loadCatalog('));
function fixture(api){const delays=[],messages=[],nodes=new Map(),byId=id=>{if(!nodes.has(id))nodes.set(id,{hidden:true,textContent:''});return nodes.get(id);},context=vm.createContext({api,byId,setInterval:()=>1,clearInterval(){},status:m=>messages.push(m),accountGeneration:1,Date,Math,setTimeout:(fn,delay)=>{delays.push(delay);fn();}});vm.runInContext(source+';globalThis.run=authenticateWithRetry;',context);return {context,delays,messages,nodes};}
const busy=()=>Object.assign(new Error('busy'),{httpStatus:429,code:'AUTH_BUSY',retryAfter:5});
(async()=>{
 let calls=0;const payload={username:'fixture',password:'fixture-secret'},first=fixture(async(path,data)=>{assert.equal(data,payload);if(calls++<2)throw busy();return {username:'fixture'};});
 assert.equal((await first.context.run('login',payload)).username,'fixture');assert.equal(calls,3);assert.equal(first.delays.length,2);assert.equal(first.nodes.get('auth-wait').hidden,true);assert.match(first.nodes.get('auth-wait-estimate').textContent,/예상 남은 대기/);assert.match(first.nodes.get('auth-wait-elapsed').textContent,/대기/);assert.ok(first.delays.every(d=>d>=5000&&d<7500));
 for(const error of [Object.assign(new Error('wrong'),{httpStatus:401}),Object.assign(new Error('rate limit'),{httpStatus:429}),new Error('network')]){
  calls=0;const item=fixture(async()=>{calls++;throw error;});await assert.rejects(()=>item.context.run('signup',payload));assert.equal(calls,1);assert.equal(item.delays.length,0);
 }
 calls=0;const bounded=fixture(async()=>{calls++;throw busy();});await assert.rejects(()=>bounded.context.run('login',payload));assert.equal(calls,18);
 let item;calls=0;item=fixture(async()=>{calls++;item.context.accountGeneration=2;throw busy();});await assert.rejects(()=>item.context.run('login',payload));assert.equal(calls,1);
 console.log('Authentication retry: busy-only jitter, bounded attempts, no repeated wrong password or ambiguous signup, account switch passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
