const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const nodes=new Map();let opened=0;
function byId(id){if(!nodes.has(id))nodes.set(id,{open:false,textContent:'',reset(){this.resetCount=(this.resetCount||0)+1;},showModal(){this.open=true;opened++;}});return nodes.get(id);}
const code=html.slice(html.indexOf('let pendingSurvey=null;'),html.indexOf('function dismissRuleSurvey'));
const c=vm.createContext({currentUser:'test',state:{},catalog:[{symbol:'005930',name:'삼성전자'}],accountGeneration:2,byId,crypto:{randomUUID:()=> 'unique-id'}});
vm.runInContext(code+';globalThis.show=openRuleSurvey;globalThis.pending=()=>pendingSurvey;',c);
c.show({strategy_id:1,symbol:'005930'},'registered');assert.equal(opened,1);assert.match(byId('rule-survey-context').textContent,/룰 등록 완료/);assert.equal(c.pending().rule_id,1);
c.show({strategy_id:1,symbol:'005930'},'history');assert.equal(opened,1); // No duplicate reset over an unanswered survey.
byId('rule-survey').open=false;c.show({draft:true,symbol:'005930'},'history');assert.equal(opened,2);assert.equal(c.pending().context,'rule_preview');assert.equal(c.pending().rule_id,null);
c.currentUser=null;byId('rule-survey').open=false;c.show({draft:true,symbol:'005930'});assert.equal(opened,2);
assert.match(html,/openRuleSurvey\(\{strategy_id:result\.id/);
assert.match(html,/openRuleSurvey\(\{draft:true/);
assert.match(html,/openRuleSurvey\(\{strategy_id:id/);
assert.match(html,/RuleReplay\.mount\(request=>api\('paper\/replay',request\),\(\)=>accountGeneration\);/);
console.log('Survey: immediate registration/preview entry, optional response, duplicate modal and signed-out guards passed');
