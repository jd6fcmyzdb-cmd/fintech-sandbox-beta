const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const code=html.slice(html.indexOf('function setupJourney('),html.indexOf('function render()'));
const context=vm.createContext({});vm.runInContext(code+';globalThis.journey=setupJourney;',context);
const data={holdings:[],rules:[],push:{subscribed:false},paper:{}};
assert.equal(context.journey(data).target,'capture');
data.holdings=[{symbol:'005930'}];assert.equal(context.journey(data).view,'rules');
data.rules=[{enabled:0}];let result=context.journey(data);assert.equal(result.steps[1],true);assert.equal(result.target,'enable');
data.push.subscribed=true;assert.equal(context.journey(data).target,'push-test');
data.push.last_test={status:'accepted',confirmed_at:0};assert.equal(context.journey(data).received,false);assert.equal(context.journey(data).target,'confirm-push-test');
data.push.last_test.confirmed_at=123;result=context.journey(data);assert.equal(result.received,true);assert.equal(result.view,'rules'); // Fulfilled rules need a new rule, not repeat onboarding.
data.rules[0].enabled=1;assert.equal(context.journey(data).target,'alerts-title');
assert.equal(context.journey(data,'denied').received,false);
data.push.recovery_required=true;assert.equal(context.journey(data).received,false);data.push.recovery_required=false;
data.push.last_test.status='failed';assert.equal(context.journey(data).received,false);data.push.last_test.status='accepted';
data.monitoring={push:{healthy:false}};assert.match(context.journey(data).copy,/복구/);
assert.equal(data.rules[0].enabled,1);assert.equal(data.push.last_test.confirmed_at,123); // Guidance never confirms receipt or changes a rule.
console.log('Setup journey: registration, rules, session-specific receipt confirmation, expired/denied connections, completed rules and unhealthy workers passed');
