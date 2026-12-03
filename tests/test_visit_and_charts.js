const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {periodRows}=require('../app/charts.js');
const rows=[{day:'2026-09-01'},{day:'2026-11-01'},{day:'2026-12-01'}];
assert.deepEqual(periodRows(rows,30),rows.slice(1));assert.deepEqual(periodRows(rows,0),rows);assert.deepEqual(periodRows([],30),[]);
const html=fs.readFileSync('app/index.html','utf8');
const code=html.slice(html.indexOf('let lastVisitRenewal='),html.indexOf('function pushEnvironment()'));
(async()=>{
 let now=1796300000000,calls=0,release;
 const context=vm.createContext({currentUser:'fixture',accountGeneration:1,document:{visibilityState:'hidden'},Date:{now:()=>now},api:()=>{calls++;return new Promise(r=>{release=r;});}});
 vm.runInContext(code+';globalThis.visit=renewOnVisit;',context);
 assert.equal(await context.visit(),false);assert.equal(calls,0);
 context.document.visibilityState='visible';const pending=context.visit();assert.equal(await context.visit(),false);assert.equal(calls,1);release({});await pending;
 assert.equal(await context.visit(),false);assert.equal(calls,1);
 now+=3600001;const next=context.visit();assert.equal(calls,2);release({});await next;
 context.currentUser=null;assert.equal(await context.visit(),false);
 console.log('Visible visits renew once per hour; hidden pages, polling and signed-out pages do not renew. Chart period filters passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
