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
 const state={jobs:[],remotes:[{name:'google',type:'drive'}],roots:['/share'],active:null,setup:null};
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
 vm.runInContext('chooseJobKind(state.remotes[0])',context);
 assert.equal(get('job-kind-dialog').open,true);
 await get('kind-selected').onclick();
 assert.equal(get('job-kind-dialog').open,false);
 const selectFolder=path=>{
  const c=get('browse-list').querySelectorAll('input[data-folder]').find(x=>x.dataset.folder===path);
  assert.ok(c,path);c.checked=true;c.onchange();
 };
 assert.equal(get('browse-select').disabled,true);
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
 assert.equal(submitted.root_files,undefined);assert.equal(submitted.trigger_mode,'schedule');assert.equal(submitted.source_root,'google:');assert.equal(submitted.target,'/share/GoogleDrive');
 assert.equal(submitted.mode,'copy');assert.equal(get('batch-dialog').open,false);
 await vm.runInContext("openBatch('google:',true)",context);
 selectFolder('google:Other');
 assert.equal(get('browse-select').disabled,false);
 get('browse-select').onclick();
 await vm.runInContext("browse('batch_target','/share/GoogleDrive')",context);
 get('browse-select').onclick();
 assert.equal(get('batch-submit').disabled,false);
 const form=get('batch-form');form.elements.mode.value='bisync';form.elements.mode.onchange();
 form.elements.trigger_mode.value='changes';form.elements.trigger_mode.onchange();
 assert.equal(get('batch-watch-options').hidden,false);assert.equal(get('batch-schedule-interval').hidden,true);
 assert.match(get('batch-auto-help').textContent,/локальный диск и Google Drive/);
 form.elements.watch_delay.value='15';form.elements.drive_interval.value='30';
 get('batch-form').onsubmit({preventDefault(){},currentTarget:get('batch-form')});
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(submitted.sources,['google:Other']);
 assert.equal(submitted.root_files,undefined);
 assert.equal(submitted.target,'/share/GoogleDrive');
 assert.equal(submitted.trigger_mode,'changes');assert.equal(submitted.watch_delay,'15');
});

test('root job defaults to full tree and exclusion picker saves literal file and folder paths',async()=>{
 const nodes=new Map(), get=id=>{if(!nodes.has(id))nodes.set(id,new Element('div',id));return nodes.get(id)};
 const fixture={jobs:[],remotes:[{name:'google',type:'drive'}],roots:['/share'],active:null,setup:null};
 const context=vm.createContext({
  FolderPaths,document:{getElementById:get,createElement:t=>new Element(t),querySelectorAll:()=>[]},
  fetch:async(url)=>{if(url==='./api/state')return {ok:true,json:async()=>fixture};
   if(url.startsWith('./api/entries?path=')){const path=decodeURIComponent(url.slice('./api/entries?path='.length));assert.equal(path,'google:');return {ok:true,json:async()=>({path,entries:[{name:'Archive',dir:true},{name:'file [1].txt',dir:false}]})}}
   throw Error(url)},
  FormData:class{constructor(form){this.values=Object.entries(form.elements).map(([k,v])=>[k,v.value])} [Symbol.iterator](){return this.values[Symbol.iterator]()}},
  setInterval:()=>0,clearInterval:()=>{},confirm:()=>true,alert:m=>{throw Error(m)}
 });
 vm.runInContext(fs.readFileSync(require.resolve('../web/app.js'),'utf8'),context);
 await new Promise(resolve=>setImmediate(resolve));
 vm.runInContext("chooseJobKind(state.remotes[0])",context);get('kind-whole').onclick();
 assert.equal(get('job-kind-dialog').open,false);
 const f=get('job-form');f.elements.mode.value='bisync';f.elements.target.value='/share/GoogleDrive';
 assert.equal(f.elements.source.value,'google:');assert.equal(f.elements.scope.value,'tree');
 await vm.runInContext("openExclusions()",context);
 for(const row of get('exclude-list').children){const check=row.children[0];check.checked=true;check.onchange()}
 get('exclude-apply').onclick();
 assert.equal(f.elements.exclude_paths.value,'Archive/\nfile [1].txt');
 const data=vm.runInContext("jobData($('job-form'))",context);
 assert.deepEqual(Array.from(data.exclusions),['Archive/','file [1].txt']);assert.equal(data.scope,'tree');assert.equal(data.job_type,'whole');
 for(const [mode,watchHidden,scheduleHidden] of [['changes',false,true],['schedule',true,false],['both',false,false]]){
  f.elements.trigger_mode.value=mode;f.elements.trigger_mode.onchange();
  assert.equal(get('job-watch-options').hidden,watchHidden);
  assert.equal(get('job-schedule-interval').hidden,scheduleHidden);
  assert.equal(f.elements.interval.disabled,scheduleHidden);assert.equal(f.elements.watch_delay.disabled,watchHidden);
  const payload=vm.runInContext("jobData($('job-form'))",context);
  assert.equal(payload.trigger_mode,mode);
  assert.equal(payload.google_docs,'export');
 }
 assert.match(get('job-auto-help').textContent,/локальный диск и Google Drive/);
 f.elements.mode.value='copy';f.elements.mode.onchange();
 assert.match(get('job-auto-help').textContent,/Google Drive. Только источник/);
 assert.equal(get('job-google-docs').hidden,false);
 f.elements.google_docs.value='links';assert.equal(vm.runInContext("jobData($('job-form')).google_docs",context),'links');
 f.elements.source.value='/share/GoogleDrive';f.elements.mode.value='copy';f.elements.mode.onchange();
 assert.equal(get('job-drive-interval').hidden,true);
 assert.equal(get('job-google-docs').hidden,true);
 assert.equal(vm.runInContext("jobData($('job-form')).google_docs",context),'export');
 vm.runInContext("state.remotes.push({name:'dropbox',type:'dropbox'})",context);
 f.elements.source.value='dropbox:Docs';f.elements.trigger_mode.value='changes';f.elements.mode.onchange();
 assert.equal(get('job-drive-interval').hidden,false);
 assert.match(get('job-auto-help').textContent,/dropbox.*метаданных/);
 assert.equal(vm.runInContext("triggerModeFor({watch_remote:true,periodic:false})",context),'changes');
 assert.match(vm.runInContext("logWarnings('ERROR cannotDownloadAbusiveFile; Duplicate object found').join(' ')",context),/подозрительного файла.*дубликаты/);
});

test('job cards expose one state-dependent action, journal and additional actions',async()=>{
 const nodes=new Map(), get=id=>{if(!nodes.has(id))nodes.set(id,new Element('div',id));return nodes.get(id)};
 const j={id:'j',name:'Test',mode:'bisync',interval:60,status:'new',source:'google:A',target:'/share/A',enabled:false,previewed:false,initialized:false};
 const fixture={jobs:[j],remotes:[{name:'google',type:'drive'}],roots:['/share'],active:null,setup:null};
 const requests=[];
 const context=vm.createContext({
  FolderPaths,document:{getElementById:get,createElement:t=>new Element(t),querySelectorAll:()=>[]},
  fetch:async(url,opts)=>{if(url==='./api/state')return {ok:true,json:async()=>fixture};requests.push([url,opts]);return {ok:true,json:async()=>({ok:true})}},
  setInterval:()=>0,clearInterval:()=>{},confirm:()=>true,alert:m=>{throw Error(m)}
 });
 vm.runInContext(fs.readFileSync(require.resolve('../web/app.js'),'utf8'),context);
 await new Promise(resolve=>setImmediate(resolve));
 const labels=()=>get('jobs').children[0].children.at(-1).children.map(b=>b.textContent);
 assert.deepEqual(labels(),['Проверить','Журнал','⋯']);
 assert.deepEqual(get('remotes').children[0].children[0].children[1].children.map(b=>b.textContent),['Синхронизировать','Обзор','⋯']);
 // Run the real preview workflow with a stub journal. Marker creation is
 // confirmed first; scheduling and initialization are not part of this action.
 vm.runInContext("openLog=async()=>{}",context);
 await vm.runInContext("run(state.jobs[0],'preview')",context);
 assert.deepEqual(requests.map(([url])=>url),['./api/markers','./api/start']);
 assert.equal(JSON.parse(requests[1][1].body).kind,'preview');
 j.previewed=true;vm.runInContext("render()",context);
 assert.deepEqual(labels(),['Первый запуск','Журнал','⋯']);
 j.initialized=true;vm.runInContext("render()",context);
 assert.deepEqual(labels(),['Включить синхронизацию','Журнал','⋯']);
 j.enabled=true;vm.runInContext("render()",context);
 assert.deepEqual(labels(),['Выключить синхронизацию','Журнал','⋯']);
 fixture.active=j.id;vm.runInContext("render()",context);
 assert.deepEqual(labels(),['Остановить','Журнал','⋯']);
 fixture.active=null;
 vm.runInContext("openActions('job','j')",context);
 const actions=get('actions-list').children.map(b=>b.textContent);
 assert.ok(actions.includes('Синхронизировать сейчас')&&actions.includes('Пробный запуск (Dry Run)')&&actions.includes('Изменить настройки')&&actions.includes('Удалить задание'));
 const form=get('job-form');form.elements.max_delete.value='20';
 for(const [mode,hidden,summary] of [['copy',true,''],['sync',false,'20 файлов'],['bisync',false,'20%']]){
  form.elements.mode.value=mode;vm.runInContext("modeHint()",context);
  assert.equal(get('job-limits').hidden,hidden);assert.equal(form.elements.max_delete.disabled,hidden);
  if(!hidden)assert.ok(get('job-limit-summary').textContent.includes(summary));
 }
 // Declining the first-time marker confirmation never starts a transfer.
 j.enabled=false;j.previewed=false;j.initialized=false;requests.length=0;
 vm.runInContext("confirm=()=>false",context);
 await vm.runInContext("run(state.jobs[0],'preview')",context);
 assert.equal(requests.length,0);
});
