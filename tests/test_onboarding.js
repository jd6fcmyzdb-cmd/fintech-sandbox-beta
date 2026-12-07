const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const guideCode=html.slice(html.indexOf('function updateInstallGuide()'),html.indexOf('updateInstallGuide();'));
const accountCode=html.slice(html.indexOf('function showAccount('),html.indexOf('function status('));
const consentCode=html.slice(html.indexOf('function loadCaptureConsent('),html.indexOf("byId('ai-consent').addEventListener"));
const nodes=new Map();
const byId=id=>{if(!nodes.has(id))nodes.set(id,{hidden:false,dataset:{}});return nodes.get(id);};
let environment={apple:false,installed:false};
const preferences=new Map([['capture-ai-consent:gemini-names-v1:fixture','1']]);
const context=vm.createContext({localStorage:{getItem:key=>preferences.get(key)},byId,pushEnvironment:()=>environment,navigator:{userAgent:'Windows Chrome'},document:{body:{classList:{toggle(){}}}},location:{hash:'#portfolio'},setView(){}});
vm.runInContext('let captureImage=null,manualSelection=new Set(),pendingSurvey=null,state=null,currentUser=null,accountGeneration=0,ruleReplay={close(){globalThis.closedReplays=(globalThis.closedReplays||0)+1;}};'+consentCode+guideCode+accountCode+';globalThis.guide=updateInstallGuide;globalThis.account=showAccount;globalThis.loaded=()=>{state={holdings:[]};};',context);
context.guide();assert.equal(byId('install-guide').open,false);
byId('install-guide').open=true;context.guide();assert.equal(byId('install-guide').open,true); // User choice survives refresh.
for(const [ua,apple] of [['Android Chrome',false],['iPhone Safari',true]]){
 byId('install-guide').dataset={};context.navigator.userAgent=ua;environment={apple,installed:false};context.guide();
 assert.equal(byId('install-guide').open,true);assert.equal(byId('install-guide').hidden,false);
}
environment.installed=true;context.guide();assert.equal(byId('install-guide').hidden,true);
context.account('fixture');assert.equal(byId('workspace').hidden,true);assert.equal(byId('workspace-loading').hidden,false);
context.loaded();context.account('fixture');assert.equal(byId('workspace').hidden,false);assert.equal(byId('workspace-loading').hidden,true);
assert.equal(byId('ai-consent').checked,true);context.account('other');assert.equal(byId('ai-consent').checked,false);context.account('fixture');assert.equal(byId('ai-consent').checked,true);
console.log('Onboarding: desktop collapse, both phone guides, preserved choice, installed app and initial loading passed');

assert.equal(context.closedReplays,3); // Account changes close private replay dialogs; same-account refresh does not.
