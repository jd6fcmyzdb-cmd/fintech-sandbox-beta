const assert=require('node:assert/strict');
const {eventIndex,clusters}=require('../app/rule_replay.js');
const points=Array.from({length:250},(_,i)=>({day:new Date(Date.UTC(2026,0,i+1)).toISOString().slice(0,10),price:100+i}));
const events=points.flatMap((p,i)=>[{id:'b'+i,day:p.day,kind:'signal_buy'},{id:'s'+i,day:p.day,kind:'signal_sell'}]);
assert.equal(eventIndex(points,events[14]),7);
for(const width of [280,700]){
 const groups=clusters(points,events,width);
 assert.equal(groups.flatMap(g=>g.events).length,500);
 assert.ok(groups.length<=Math.max(2,Math.floor((width-60)/86))*2);
 assert.ok(groups.every(g=>g.events.every(e=>e.kind.endsWith(g.side))));
}
console.log('Replay chart: compact persistent callouts retain every signal, map dates and separate sides');
