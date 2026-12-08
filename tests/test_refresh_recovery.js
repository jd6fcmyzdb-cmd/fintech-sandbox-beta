const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const wrapper=html.slice(html.indexOf('async function refresh()'),html.indexOf('async function refreshState()'));
const core=html.slice(html.indexOf('async function refreshState()'),html.indexOf('async function syncExistingPush()'));
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
(async()=>{
 let pending=deferred(),calls=0;
 const context=vm.createContext({refreshState:()=>{calls++;return pending.promise;}});
 vm.runInContext('let refreshInFlight=null;'+wrapper+';globalThis.read=refresh;globalThis.invalidate=()=>{refreshInFlight=null;};',context);
 const first=[context.read(),context.read(),context.read()];
 assert.equal(calls,1);pending.resolve({ready:true});
 assert.ok((await Promise.all(first)).every(r=>r.ready));
 pending=deferred();const errors=[context.read(),context.read()];
 pending.reject(Error('fixture failure'));assert.ok((await Promise.allSettled(errors)).every(r=>r.status==='rejected'));
 pending=deferred();const old=pending,oldRead=context.read();
 context.invalidate();pending=deferred();const fresh=context.read();const expected=calls;
 old.resolve('old account');await oldRead;
 const also=context.read();assert.equal(calls,expected);pending.resolve('new account');
 assert.deepEqual(await Promise.all([fresh,also]),['new account','new account']);
 const baseline={holdings:[],alerts:[],push:{enabled:true},paper:{active:[{id:1}]}};
 const fallback=vm.createContext({api:async path=>{if(path==='state')return baseline;throw Error('detail unavailable');},byId:()=>({dataset:{}}),render:()=>{fallback.rendered++;},syncExistingPush:()=>{},status:()=>{},rendered:0});
 vm.runInContext('let refreshSequence=0,paperDeepLink=null,paperDetail={strategy:{id:1,active_slot:1}},paperViewSequence=0,paperDetailFailed=false,state,latestAlert=null;'+core+';globalThis.run=refreshState;globalThis.inspect=()=>({state,paperDetailFailed});',fallback);
 assert.equal(await fallback.run(),baseline);assert.equal(fallback.rendered,1);assert.equal(fallback.inspect().paperDetailFailed,true);assert.equal(fallback.inspect().state,baseline);
 const statusNode={dataset:{},classList:{toggle(){}}};
 const localized=vm.createContext({byId:()=>statusNode});
 vm.runInContext(html.slice(html.indexOf('function status('),html.indexOf('async function api('))+';globalThis.show=status;',localized);
 for(const message of ['Failed to fetch','서버에 연결하지 못했어요. 인터넷 연결을 확인한 뒤 다시 시도해 주세요.','서버 연결을 준비하고 있어요. 잠시 후 다시 시도해 주세요.']){
  localized.show(message,true);assert.equal(statusNode.dataset.connectionFailure,'true');
  const recovered=vm.createContext({api:async()=>baseline,byId:()=>statusNode,render(){},syncExistingPush(){},status:localized.show});
  vm.runInContext('let refreshSequence=0,paperDeepLink=null,paperDetail=null,paperViewSequence=0,paperDetailFailed=false,state,latestAlert=null;'+core+';globalThis.run=refreshState;',recovered);
  await recovered.run();assert.equal(statusNode.dataset.connectionFailure,'false');assert.match(statusNode.textContent,/다시 연결/);
 }
 console.log('Refresh recovery: shared request, failure retry, account invalidation and detail-only failure passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
