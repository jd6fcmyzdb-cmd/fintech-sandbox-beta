const assert=require('node:assert/strict'),fs=require('node:fs');
const {cropBox,canUseImage,mount}=require('../app/capture_image.js');
assert.deepEqual(cropBox(1000,2000,[10,40,20,80]),{x:100,y:400,width:300,height:1200});
for(const values of [[50,40,0,100],[0,100,99,100],[-1,50,0,100],[0,101,0,100]])assert.throws(()=>cropBox(1000,2000,values));
assert.equal(canUseImage({image_enabled:true,capacity_available:true,remaining:1}),true);
assert.equal(canUseImage({image_enabled:true,capacity_available:true,remaining:0}),false);
assert.equal(canUseImage({image_enabled:true,capacity_available:false,daily_exempt:true}),false);
class Node{
 constructor(){this.value='0';this.checked=false;this.width=100;this.height=100;this.open=false;this.textContent='';}
 addEventListener(){} close(){this.open=false;}showModal(){this.open=true;}
 getContext(){return {fillRect(){},drawImage(){}};}toDataURL(){return 'data:image/jpeg;base64,fixture';}
}
const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new Node());return nodes.get(id);};
global.document={getElementById:get};global.Image=class{constructor(){this.width=300;this.height=600;}async decode(){}};
const oldURL=global.URL;global.URL={createObjectURL:()=> 'blob:fixture',revokeObjectURL(){}};
(async()=>{let count=0,account=1,file={name:'fixture'};const ui=mount({getFile:()=>file,getGeneration:()=>account,onOcr(){},onSubmit:async()=>{count++;return ()=>{};}});
await ui.open(file);await get('capture-image-send').onclick();assert.equal(count,0);assert.match(get('capture-image-error').textContent,/동의/);
get('capture-image-consent').checked=true;get('capture-crop-left').value=10;get('capture-crop-left').oninput();assert.equal(get('capture-image-consent').checked,false);
get('capture-image-consent').checked=true;await get('capture-image-send').onclick();assert.equal(count,1);assert.equal(get('capture-image-dialog').open,false);
await ui.open(file);get('capture-image-consent').checked=true;account++;await get('capture-image-send').onclick();assert.equal(count,1);
for(const code of ['AI_BUSY','AI_LIMIT']){
 let fallback=0;const next=mount({getFile:()=>file,getGeneration:()=>account,onOcr(){fallback++;},onSubmit:async()=>{throw Object.assign(new Error('busy'),{code});}});
 await next.open(file);get('capture-image-consent').checked=true;await get('capture-image-send').onclick();assert.equal(fallback,1);assert.equal(get('capture-image-dialog').open,false);
}
let fallback=0;const cancelled=mount({getFile:()=>file,getGeneration:()=>account,onOcr(){fallback++;},onSubmit:async()=>{account++;throw Object.assign(new Error('busy'),{code:'AI_BUSY'});}});
await cancelled.open(file);get('capture-image-consent').checked=true;await get('capture-image-send').onclick();assert.equal(fallback,0);
const html=fs.readFileSync('app/index.html','utf8');assert.ok(html.indexOf('CaptureImage.canUseImage(imageQuota)')<html.indexOf('const text=await PortfolioCapture.recognize'));
// The server authorizes one inline stylesheet by hash: capture layout must be inside it.
assert.equal((html.match(/<style>/g)||[]).length,1);
assert.ok(html.indexOf('#capture-image-canvas{')<html.indexOf('</style>'));
delete global.document;delete global.Image;global.URL=oldURL;console.log('Direct image: crop bounds, fresh consent, zero upload before consent, quota fallback and account switch passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
