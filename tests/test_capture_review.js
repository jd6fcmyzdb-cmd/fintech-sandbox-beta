const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const html=fs.readFileSync('app/index.html','utf8');
class Node{
 constructor(tag){this.tag=tag;this.children=[];this.hidden=true;this.value='';}
 append(...items){this.children.push(...items);for(const item of items)item.parent=this;}
 replaceChildren(...items){this.children=[];this.append(...items);}
 querySelector(){return this.children[0]?.children[0]||null;}
 remove(){this.parent.children=this.parent.children.filter(x=>x!==this);}
 scrollIntoView(){}
}
const nodes=new Map(),byId=id=>{if(!nodes.has(id))nodes.set(id,new Node('div'));return nodes.get(id);};
const catalog=[...Array.from({length:50},(_,i)=>({name:'국내'+i,region:'KR',symbol:'KR'+i})),...Array.from({length:50},(_,i)=>({name:'미국'+i,region:'US',symbol:'US'+i}))];
const c=vm.createContext({byId,catalog,currentUser:'test',state:{},document:{createElement:tag=>new Node(tag)},textNode:(tag,text)=>Object.assign(new Node(tag),{textContent:text}),Option:function(text,value){return {text,value};}});
vm.runInContext(html.slice(html.indexOf('function createRow('),html.indexOf('function list(')),c);
vm.runInContext(html.slice(html.indexOf('function clearCaptureDraft('),html.indexOf('function clearCapturePreview(')),c);
c.createRow({symbol:'KR0'});const groups=byId('drafts').children[0].children[0].children[0].children.slice(1);
assert.deepEqual(groups.map(g=>g.label),['국내 50종목','미국 50종목']);assert.equal(groups[0].children.length,50);
assert.equal(byId('capture-add-row').hidden,false);byId('capture-add-row').onclick();assert.equal(byId('drafts').children.length,2);
c.createRow({symbol:'KR0'});assert.equal(byId('drafts').children.length,2); // Same recognized stock does not duplicate.
byId('raw-text').value='previous photo text';c.clearCaptureDraft();assert.equal(byId('drafts').children.length,0);assert.equal(byId('raw-text').value,'');
for(const id of ['recognized','save-drafts','draft-note','capture-add-row'])assert.equal(byId(id).hidden,true);
assert.match(html,/clearCapturePreview\(\);clearCaptureDraft\(\);const photo=/);
c.currentUser=null;byId('capture-add-row').onclick();assert.equal(byId('drafts').children.length,0);
console.log('Capture review: live catalog counts, adding missing names, clearing stale photo drafts, duplicate and account guards passed');
