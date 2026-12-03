const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
const source=html.slice(html.indexOf('const detailChoices=new Map();'),html.indexOf('function textNode('));
class Element{
  constructor(){this.dataset={};this.isConnected=true;this.children=[];this.listeners={};}
  append(...nodes){this.children.push(...nodes);}
  addEventListener(name,listener){this.listeners[name]=listener;}
  toggle(value){this.open=value;this.listeners.toggle();}
}
const context=vm.createContext({document:{createElement:()=>new Element()},textNode:(tag,text)=>({tag,text})});
vm.runInContext(source+';globalThis.make=moreDetails;globalThis.clear=()=>detailChoices.clear();',context);
const first=context.make('rule-1','確認');assert.equal(first.open,false);
first.toggle(true);const refreshed=context.make('rule-1','確認');assert.equal(refreshed.open,true);
assert.equal(context.make('rule-2','別').open,false);
first.isConnected=false;first.toggle(false);assert.equal(context.make('rule-1','確認').open,true);
refreshed.toggle(false);assert.equal(context.make('rule-1','確認').open,false);
first.isConnected=true;first.toggle(true);context.clear();assert.equal(context.make('rule-1','確認').open,false);
assert.match(html,/<details id="chart-records" class="compact-details">/);
assert.match(html,/if\(monitor.state==='waiting'\)item.append/);
assert.match(html,/if \(jobs.failed\) \{progress.push/);
console.log('Disclosure choices: closed by default, stable during refresh, isolated keys, ignored removed nodes, reset for sign-out; important warnings stay visible');
