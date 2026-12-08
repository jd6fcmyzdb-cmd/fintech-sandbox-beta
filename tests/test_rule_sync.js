const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8'),nodes=new Map();
function byId(id){if(!nodes.has(id))nodes.set(id,{open:false,textContent:'',showModal(){this.open=true;},close(){this.open=false;},addEventListener(name,fn){this[name]=fn;}});return nodes.get(id);}
const context=vm.createContext({byId,resolveRuleSync:null});
vm.runInContext(html.slice(html.indexOf('function closeRuleSync('),html.indexOf('function chooseSimulationSource('))+';globalThis.ask=askRuleSync;',context);
(async()=>{
 for(const [id,expected] of [['rule-sync-yes',true],['rule-sync-no',false],['rule-sync-close',null]]){
  const pending=context.ask({linked:[{id:2},{id:3}]});assert.equal(byId('rule-sync-dialog').open,true);assert.match(byId('rule-sync-count').textContent,/2개/);
  byId(id).onclick();assert.equal(await pending,expected);assert.equal(byId('rule-sync-dialog').open,false);
 }
 const pending=context.ask({linked:[{id:2}]});let prevented=false;byId('rule-sync-dialog').cancel({preventDefault(){prevented=true;}});assert.equal(await pending,null);assert.ok(prevented);
 assert.match(html,/sync_simulations:sync/);assert.match(html,/edit\.generation!==accountGeneration/);
 console.log('Rule sync: explicit yes, rule-only, cancel, Escape and account-generation guards passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
