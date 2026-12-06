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

(async()=>{
 const {createMusic}=require('../app/rule_replay.js');let started=0,stopped=0,closed=0;
 globalThis.AudioContext=class {
  constructor(){this.state='running';this.sampleRate=8000;this.destination={};}
  async resume(){}
  createBuffer(channels,length){return {getChannelData(){return new Float32Array(length);}};}
  createBufferSource(){return {connect(){},disconnect(){},start(){started++;},stop(){stopped++;}};}
  async close(){closed++;}
 };
 const music=createMusic();assert.equal(await music.prepare(),true);assert.equal(started,0);assert.equal(music.isPlaying(),false);assert.equal(await music.start(),false);
 music.setEnabled(true);assert.equal(await music.start(),true);assert.equal(await music.start(),false);assert.equal(started,1);assert.equal(music.isPlaying(),true);
 music.stop();assert.equal(stopped,1);assert.equal(music.isPlaying(),false);await music.start();assert.equal(started,2);music.dispose();assert.equal(stopped,2);assert.equal(closed,1);
 delete globalThis.AudioContext;
 console.log('Background music: gesture preparation, one audio source, actual playback state and cleanup passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

const {crossedEvents}=require('../app/rule_replay.js');
const seen=new Set();let fresh=crossedEvents(points,events,7,seen);assert.equal(fresh.length,16);fresh.forEach(e=>seen.add(e.id));
assert.equal(crossedEvents(points,events,7,seen).length,0);assert.equal(crossedEvents(points,events,3,seen).length,0);
assert.equal(crossedEvents(points,events,249,seen).length,484);
console.log('Presentation progress: emits crossed events once across pause, rewind and finish');
