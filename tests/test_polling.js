const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8'),source=html.slice(html.lastIndexOf('setInterval(() => {'),html.indexOf("document.addEventListener('visibilitychange'"));
let callback,delay,reads=0,usage=0;const context=vm.createContext({document:{visibilityState:'hidden'},currentUser:'fixture',Math,setInterval:(fn,ms)=>{callback=fn;delay=ms;},usageTracker:{retry(){usage++;}},refresh:()=>{reads++;return Promise.resolve();},status(){}});vm.runInContext(source,context);
assert.ok(delay>=12000&&delay<18000);callback();assert.equal(reads,0);assert.equal(usage,0);
context.document.visibilityState='visible';callback();assert.equal(reads,1);assert.equal(usage,1);
context.currentUser=null;callback();assert.equal(reads,1);
console.log('Polling: randomized intervals, no hidden/signed-out refresh, foreground refresh preserved');
