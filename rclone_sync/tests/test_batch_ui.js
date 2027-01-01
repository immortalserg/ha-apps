'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const FolderPaths=require('../web/paths.js');
class Element {
 constructor(tag='div',id=''){
  this.tagName=tag;this.id=id;this.children=[];this.dataset={};this.hidden=false;this.disabled=false;this.open=false;this.value='';this._text='';
  this.elements=new Proxy({}, {get:(target,key)=>target[key]||(target[key]=new Element('input',key))});
 }
 set textContent(value){this._text=value;this.children=[];}
 get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
 append(...nodes){this.children.push(...nodes)}
 prepend(...nodes){this.children.unshift(...nodes)}
 replaceChildren(...nodes){this.children=nodes;this._text=''}
 addEventListener(name,fn){this['on'+name]=fn}
 setAttribute(){}
 showModal(){this.open=true}
 close(){this.open=false;this.onclose?.()}
 reset(){for(const f of Object.values(this.elements))f.value='';if(this.id==='batch-form')Object.assign(this.elements.mode,{value:'copy'});if(this.id==='batch-form'){this.elements.interval.value='60';this.elements.max_delete.value='20'}}
 querySelectorAll(selector){
  if(selector==='input,select,button')return [...Object.values(this.elements),...this.children];
  return this.children.flatMap(n=>[...(selector==='input[data-folder]'&&n.tagName==='input'&&n.dataset.folder?[n]:[]),...n.querySelectorAll(selector)]);
 }
 querySelector(){return null}
}
test('batch UI selects nested folders, chooses destination and submits disabled job batch',async()=>{
 const nodes=new Map(), get=id=>{if(!nodes.has(id))nodes.set(id,new Element('div',id));return nodes.get(id)};
 const dirs={'google:':['Documents','Projects','Other'],'google:Projects':['2026'],'/share':['GoogleDrive'],'/share/GoogleDrive':[]};
 let submitted=null;
 const state={jobs:[],remotes:[{name:'google',type:'alias'}],roots:['/share'],active:null,setup:null};
 const context=vm.createContext({
  FolderPaths, document:{getElementById:get,createElement:t=>new Element(t),querySelectorAll:()=>[]},
  fetch:async(url,opts)=>{
   const pathname=url.replace('./api/','');
   if(pathname==='state')return {ok:true,json:async()=>state};
   if(pathname.startsWith('dirs?path=')){const path=decodeURIComponent(pathname.slice(10));assert.ok(path in dirs,path);return {ok:true,json:async()=>({path,dirs:dirs[path]})}}
   if(pathname==='jobs/batch'){submitted=JSON.parse(opts.body);return {ok:true,json:async()=>({jobs:[{},{}]})}}
   throw Error(url);
  },
  FormData:class{constructor(form){this.values=Object.entries(form.elements).map(([k,v])=>[k,v.value])} [Symbol.iterator](){return this.values[Symbol.iterator]()}},
  setInterval:()=>0,clearInterval:()=>{},confirm:()=>true,alert:m=>{throw Error(m)}
 });
 vm.runInContext(fs.readFileSync(require.resolve('../web/app.js'),'utf8'),context);
 // Startup refresh is asynchronous.
 await new Promise(resolve=>setImmediate(resolve));
 await vm.runInContext("openBatch('google:',true)",context);
 const selectFolder=path=>{
  const c=get('browse-list').querySelectorAll('input[data-folder]').find(x=>x.dataset.folder===path);
  assert.ok(c,path);c.checked=true;c.onchange();
 };
 selectFolder('google:Documents');
 await vm.runInContext("loadDirs('google:Projects')",context);
 selectFolder('google:Projects/2026');
 assert.match(get('browse-count').textContent,/2 \/ 30/);
 get('browse-select').onclick();
 await vm.runInContext("browse('batch_target','/share')",context);
 await vm.runInContext("loadDirs('/share/GoogleDrive')",context);
 get('browse-select').onclick();
 assert.match(get('batch-selected').textContent,/\/share\/GoogleDrive\/Documents/);
 assert.match(get('batch-selected').textContent,/\/share\/GoogleDrive\/Projects\/2026/);
 get('batch-form').onsubmit({preventDefault(){},currentTarget:get('batch-form')});
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(submitted.sources,['google:Documents','google:Projects/2026']);
 assert.equal(submitted.source_root,'google:');assert.equal(submitted.target,'/share/GoogleDrive');
 assert.equal(submitted.mode,'copy');assert.equal(get('batch-dialog').open,false);
});
