const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const guideCode=html.slice(html.indexOf('function updateInstallGuide()'),html.indexOf('updateInstallGuide();'));
const accountCode=html.slice(html.indexOf('function showAccount('),html.indexOf('function status('));
const nodes=new Map();
const byId=id=>{if(!nodes.has(id))nodes.set(id,{hidden:false,dataset:{}});return nodes.get(id);};
let environment={apple:false,installed:false};
const context=vm.createContext({byId,pushEnvironment:()=>environment,navigator:{userAgent:'Windows Chrome'},document:{body:{classList:{toggle(){}}}},location:{hash:'#portfolio'},setView(){}});
vm.runInContext('let state=null,currentUser=null,accountGeneration=0;'+guideCode+accountCode+';globalThis.guide=updateInstallGuide;globalThis.account=showAccount;globalThis.loaded=()=>{state={holdings:[]};};',context);
context.guide();assert.equal(byId('install-guide').open,false);
byId('install-guide').open=true;context.guide();assert.equal(byId('install-guide').open,true); // User choice survives refresh.
for(const [ua,apple] of [['Android Chrome',false],['iPhone Safari',true]]){
 byId('install-guide').dataset={};context.navigator.userAgent=ua;environment={apple,installed:false};context.guide();
 assert.equal(byId('install-guide').open,true);assert.equal(byId('install-guide').hidden,false);
}
environment.installed=true;context.guide();assert.equal(byId('install-guide').hidden,true);
context.account('fixture');assert.equal(byId('workspace').hidden,true);assert.equal(byId('workspace-loading').hidden,false);
context.loaded();context.account('fixture');assert.equal(byId('workspace').hidden,false);assert.equal(byId('workspace-loading').hidden,true);
console.log('Onboarding: desktop collapse, both phone guides, preserved choice, installed app and initial loading passed');
