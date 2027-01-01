'use strict';
const $=id=>document.getElementById(id);
let state={jobs:[],remotes:[],roots:[],active:null,setup:null}, logId=null, browseField=null, browsePath='', refreshing=false;
let setupKey='', editingRemote=null, providers=[], setupSubmitting=false, oauthWatch=null, checkingRemote=null;
let batchRoot='', batchSources=[], pendingRoot='', pendingSources=[], batchSaving=false, browseRequest=0;
let pendingJob=null, actionSubject=null, actionRenderKey='';
let kindRemote=null, editingJob=null, excludePending=[], excludeRoot='', excludePath='', excludeRequest=0;
const REDIRECT_ORIGIN_KEY='rclone-sync.google-oauth-origin';
function redirectPreference(){try{return localStorage.getItem(REDIRECT_ORIGIN_KEY)||''}catch{return ''}}
function rememberRedirect(uri){try{localStorage.setItem(REDIRECT_ORIGIN_KEY,new URL(uri).origin)}catch{}}
function normalizeRedirect(){const field=$('drive-form').elements.redirect;const uri=RedirectURI.normalize(field.value,location.href);field.value=uri;rememberRedirect(uri);return uri}
const setupBusy=()=>state.setup&&['working','question','oauth','web_oauth','exchanging','cancelling'].includes(state.setup.phase);
const statuses={new:'Новое',running:'Выполняется',preview_ok:'Пробный запуск успешен',success:'Успешно',error:'Ошибка',cancelled:'Остановлено',interrupted:'Прервано'};
const modes={copy:'Copy',sync:'Sync',bisync:'Bisync'};
function el(tag, cls, txt){const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n}
function btn(txt, fn, cls='secondary', disabled=false){const b=el('button',cls,txt);b.type='button';b.disabled=disabled;b.addEventListener('click',()=>safe(fn));return b}
function diagnostic(target,msg,err=true){
 target.textContent=msg;
 if(err&&/\bAPI_DISABLED\b/.test(msg)){
  const link=el('a','diagnostic-action','Включить Google Drive API ↗');
  link.href='https://console.cloud.google.com/apis/library/drive.googleapis.com';
  link.target='_blank';link.rel='noopener noreferrer';
  target.append(link);
 }
 return target;
}
function notice(msg, err=false){const n=$('notice');n.hidden=false;n.className='notice'+(err?' error':'');diagnostic(n,msg,err);}
async function safe(fn){try{await fn()}catch(e){notice(e.message,true)}}
async function api(path,data){const options=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Rclone-Sync':'1'},body:JSON.stringify(data)};const r=await fetch('./api/'+path,options);const value=await r.json();if(!r.ok)throw Error(value.error||'Ошибка запроса');return value}
async function post(path,data,msg){await api(path,data);if(msg)notice(msg);await refresh()}
function date(v){if(!v)return '—';return new Date(typeof v==='number'?v*1000:v).toLocaleString()}
function busyJobs(){return !!state.active||setupBusy()||pendingJob!==null}
function moreButton(kind,id){
 const b=btn('⋯',()=>openActions(kind,id),'secondary more-action');
 b.setAttribute('aria-label','Дополнительные действия');b.title='Дополнительные действия';return b
}
async function toggleSchedule(j){
 if(!j.enabled&&!confirm('Включить автоматическую синхронизацию: '+autoLabel(j)+'? Изменения и удаления будут выполняться без ручного подтверждения.'))return;
 await post('schedule',{id:j.id,enabled:!j.enabled},j.enabled?'Автоматическая синхронизация выключена.':'Автоматическая синхронизация включена.');
}
function triggerModeFor(j){
 const watch=!!(j?.watch_local||j?.watch_drive||j?.watch_remote),schedule=j?.periodic!==false;
 return watch?(schedule?'both':'changes'):'schedule'
}
function autoLabel(j){
 const mode=triggerModeFor(j);
 if(mode==='changes')return 'По изменениям';
 if(mode==='both')return 'По изменениям + каждые '+j.interval+' мин';
 return 'По времени · каждые '+j.interval+' мин'
}
function triggerLabel(v){return (v||'').split('+').map(x=>({local:'локальные изменения',drive:'Google Drive',remote:'облачные изменения',schedule:'расписание',manual:'вручную'})[x]||'').filter(Boolean).join(' + ')}
function primaryJob(j){
 const busy=busyJobs();
 if(state.active===j.id)return btn('Остановить',()=>post('stop',{},'Остановка…'),'danger');
 if(pendingJob===j.id)return btn('Подготовка…',()=>{},'secondary',true);
 if(j.enabled)return btn('Выключить синхронизацию',()=>toggleSchedule(j),'secondary');
 if(!j.previewed)return btn('Проверить',()=>run(j,'preview'),'primary',busy);
 if(j.mode==='bisync'&&!j.initialized)return btn('Первый запуск',()=>run(j,'initialize'),'primary',busy);
 return btn('Включить синхронизацию',()=>toggleSchedule(j),'primary',busy)
}
function openActions(kind,id){
 actionSubject={kind,id};actionRenderKey='';renderActions();$('actions-dialog').showModal()
}
function renderActions(){
 if(!actionSubject)return;
 const {kind,id}=actionSubject;
 const item=kind==='job'?state.jobs.find(j=>j.id===id):state.remotes.find(r=>r.name===id);
 if(!item){if($('actions-dialog').open)$('actions-dialog').close();return}
 const busy=busyJobs(),key=JSON.stringify([kind,id,item,busy,checkingRemote]);
 if(key===actionRenderKey)return;actionRenderKey=key;
 $('actions-title').textContent=item.name+' — действия';
 const list=$('actions-list');list.replaceChildren();
 function add(label,fn,cls='secondary',disabled=false){
  list.append(btn(label,async()=>{$('actions-dialog').close();await fn()},cls,disabled));
 }
 if(kind==='job'){
  const j=item;
  add('Синхронизировать сейчас',()=>run(j,'run'),'secondary',busy||!j.previewed||(j.mode==='bisync'&&!j.initialized));
  add('Пробный запуск (Dry Run)',()=>run(j,'preview'),'secondary',busy);
  // Primary action walks the user through the safe first-run flow.
  if(j.mode==='bisync'&&!j.initialized&&j.previewed)add('Первый запуск',()=>run(j,'initialize'),'secondary',busy);
  add('Изменить настройки',()=>openJob(j),'secondary',busy);
  if(j.blocked_files?.length)add('Повторно проверить пропущенные',async()=>{if(confirm('Сбросить список автоматически пропущенных файлов? После этого потребуется новая проверка и для Bisync — первый запуск.'))await post('reset_blocked',{id:j.id},'Список пропущенных сброшен. Выполните проверку.')},'secondary',busy);
  add('Удалить задание',async()=>{if(confirm('Удалить только задание? Файлы не удаляются.'))await post('delete_job',{id:j.id},'Задание удалено.')},'danger',busy);
 }else{
  add('Проверить доступ',()=>checkRemote(item),'secondary',busy||checkingRemote!==null);
  add('Настроить хранилище',()=>openSetup(item),'secondary',busy);
  add('Удалить хранилище',async()=>{if(confirm('Удалить настройки хранилища '+item.name+'? Файлы в облаке не удаляются.'))await post('remove_remote',{name:item.name},'Хранилище удалено.')},'danger',busy);
 }
}
function render(){
 $('remote-count').textContent=state.remotes.length;
 $('job-count').textContent=state.jobs.length;
 $('schedule-count').textContent=state.jobs.filter(j=>j.enabled).length;
 $('activity').textContent=state.active?'● Выполняется':setupBusy()?'● Подключение хранилища':'● Готов';
 const r=$('remotes');r.replaceChildren();
 if(!state.remotes.length)r.append(el('div','empty','Нет подключённых хранилищ.'));
 for(const remote of state.remotes){
  const row=el('div','entry'),top=el('div','top'),text=el('div'),actions=el('div','actions');
  text.append(el('div','entry-title',remote.name),el('div','remote-type',remote.type));
  actions.append(btn('Синхронизировать',()=>chooseJobKind(remote),'primary',busyJobs()),
   btn('Обзор',()=>browse(null,remote.name+':'),'secondary',busyJobs()),moreButton('remote',remote.name));
  top.append(text,actions);row.append(top);r.append(row)
 }
 const jobs=$('jobs');jobs.replaceChildren();
 if(!state.jobs.length)jobs.append(el('div','empty','Создайте и проверьте задание.'));
 for(const j of state.jobs){
  const row=el('article','entry'),top=el('div','top'),text=el('div');text.append(el('div','entry-title',j.name),el('div','entry-meta',modes[j.mode]+(j.scope==='files'?' · Только файлы':j.job_type==='selected'?' · Выбранная папка':j.job_type==='whole'?' · Вся папка':'')+' · '+autoLabel(j)+(j.enabled?' · включено':' · выключено')));top.append(text,el('div','pill'+(['error','cancelled','interrupted'].includes(j.status)?' error':''),statuses[j.status]||j.status));row.append(top);
  const paths=el('div','paths');paths.append(el('span','',j.source),el('span','',(j.mode==='bisync'?'↔':'→')+' '+j.target));row.append(paths);
  row.append(el('div','entry-meta','Последний запуск: '+date(j.last_run)+(j.last_trigger?' · '+triggerLabel(j.last_trigger):'')+(j.enabled&&j.next_run?' · по расписанию: '+date(j.next_run):'')+(j.mode==='bisync'?(j.initialized?' · Bisync готов':' · Требуется инициализация'):'')));
  if(j.google_docs==='links')row.append(el('div','entry-meta','Google Документы: ссылки в браузере'+(j.doc_links?(' · '+Object.keys(j.doc_links).length):'')));
  if(j.doc_protected?.length)row.append(el('div','entry-meta','Защищено прежних экспортов: '+j.doc_protected.length));
  if(j.exclusions?.length)row.append(el('div','entry-meta','Исключено: '+j.exclusions.length));
  if(j.blocked_files?.length){
   const details=el('details','limit-options'),summary=el('summary','monitor-warning','Пропущено провайдером: '+j.blocked_files.length);
   details.append(summary);for(const path of j.blocked_files)details.append(el('div','entry-meta',path));row.append(details);
  }
  if(j.enabled&&j.auto_pending)row.append(el('div','entry-meta','Ожидает автоматического запуска: '+date(j.auto_pending)));
  if(j.enabled)for(const m of Object.values(j.monitor_status||{}))row.append(el('div',m.warning?'entry-meta monitor-warning':'entry-meta',m.message));
  const a=el('div','job-actions');
  a.append(primaryJob(j),btn('Журнал',()=>openLog(j)),moreButton('job',j.id));
  row.append(a);jobs.append(row)
 }
 $('job-new').disabled=busyJobs()||batchSaving;$('drive-open').disabled=!!state.active||pendingJob!==null;$('drive-open').textContent=setupBusy()?'Продолжить подключение':'+ Хранилище';$('import-open').disabled=busyJobs();$('local-open').disabled=busyJobs();if($('actions-dialog').open)renderActions();
 if($('drive-dialog').open&&state.setup&&$('drive-form').hidden&&!setupSubmitting)renderSetup(state.setup);
}
async function refresh(){if(refreshing)return;refreshing=true;try{state=await api('state');render();if(logId){if(!state.jobs.some(j=>j.id===logId)){logId=null;$('log-panel').hidden=true}else await updateLog()}}finally{refreshing=false}}
async function run(j,kind){
 if(pendingJob!==null)return;
 if(kind==='initialize'&&!confirm('Первичная Bisync объединит каталоги. Одноимённые файлы в Google Drive могут быть переименованы без удаления. При новом запрете скачивания приложение исключит файл и автоматически переинициализирует Bisync; возможен возврат ранее удалённых файлов или выбор более новой версии. Проверьте Dry Run и резервные копии. Продолжить?'))return;
 if(kind==='run'&&j.mode!=='copy'&&!confirm('Синхронизация может изменять и удалять файлы. Запустить?'))return;
 const prepare=kind==='preview'&&j.mode==='bisync'&&!j.initialized;
 if(prepare&&!confirm('Для проверки Bisync будут созданы пустые защитные файлы RCLONE_TEST в обеих папках, если их ещё нет. Пользовательские файлы не будут изменены. Продолжить?'))return;
 pendingJob=j.id;render();
 try{
  if(prepare){notice('Проверяем доступ и подготавливаем маркеры…');await api('markers',{id:j.id})}
  await post('start',{id:j.id,kind},kind==='preview'?'Пробный запуск начат.':'Задание запущено.');
  await openLog(j)
 }finally{pendingJob=null;render()}
}
async function openLog(j){logId=j.id;$('log-title').textContent='Журнал: '+j.name;$('log-panel').hidden=false;await updateLog();$('log-panel').scrollIntoView({behavior:'smooth'})}
function logWarnings(log){
 const messages=[];
 if(/cannotDownloadAbusiveFile|identified as malware or spam/i.test(log))messages.push('Google Drive заблокировал скачивание подозрительного файла. Приложение исключает его с обеих сторон и повторяет синхронизацию, если это единственная причина ошибки. Защита Google не обходится.');
 if(/Duplicate object found/i.test(log))messages.push('В хранилище есть объекты с одинаковым именем и путём. Приложение автоматически переименовывает однозначно различимые файлы Google Drive с OAuth при настоящем запуске. Если дубликаты остались, проверьте разрешения, одноимённые папки и ярлыки. Ничего не удаляется автоматически.');
 return messages;
}
async function updateLog(){const data=await api('log?id='+encodeURIComponent(logId));const p=$('log-content');if(p.textContent!==data.text){p.textContent=data.text||'Журнал пока пуст.';p.scrollTop=p.scrollHeight}
 const warnings=logWarnings(data.text||''),note=$('log-warning');note.hidden=!warnings.length;note.textContent=warnings.join('\n\n');
}
function exclusionLines(value){return [...new Set(String(value||'').split(/\r?\n/).filter(p=>p.length))]}
function exclusionSummary(){
 const f=$('job-form'),count=exclusionLines(f.elements.exclude_paths.value).length;
 $('job-exclusions-summary').textContent='Исключения'+(count?' · '+count:'');
}
function openJob(j){
 const f=$('job-form');f.reset();editingJob=j||null;$('job-title').textContent=j?'Изменить задание':'Новое задание';
 if(j)for(const k of ['id','name','mode','source','target','interval','max_delete'])f.elements[k].value=j[k];
 f.elements.job_type.value=j?.job_type||'whole';f.elements.scope.value=j?.scope||'tree';f.elements.exclude_paths.value=(j?.exclusions||[]).join('\n');
 $('job-legacy-scope').hidden=j?.scope!=='files';$('job-exclusions').hidden=j?.job_type==='selected'&&!j?.exclusions?.length;
 $('job-exclusions').open=!j||!!j?.exclusions?.length;exclusionSummary();setAuto('job',j);$('job-limits').open=false;modeHint();$('job-dialog').showModal()
}
function chooseJobKind(remote=null){
 kindRemote=remote;$('job-kind-dialog').showModal()
}
function openRootJob(remote=null){
 openJob();const f=$('job-form');
 if(remote){f.elements.name.value=remote.name;f.elements.source.value=remote.name+':'}
 f.elements.scope.value='tree';f.elements.job_type.value='whole';$('job-title').textContent='Вся папка с исключениями';$('job-exclusions').open=true;autoUi('job')
}
$('kind-whole').onclick=()=>{$('job-kind-dialog').close();openRootJob(kindRemote)};
$('kind-selected').onclick=()=>{$('job-kind-dialog').close();return safe(()=>openBatch(kindRemote?kindRemote.name+':':'',true))};
function exclusionAncestor(relative){return excludePending.some(p=>p.endsWith('/')&&relative.startsWith(p)&&p!==relative)}
function renderExcludeCount(){$('exclude-count').textContent='Исключено: '+excludePending.length+' / 200'}
async function loadExclusions(path){
 const request=++excludeRequest;excludePath='';const list=$('exclude-list');list.replaceChildren(el('div','empty','Загрузка…'));
 $('exclude-up').disabled=true;$('exclude-apply').disabled=true;
 try{
  if(path!==excludeRoot)FolderPaths.relative(path,excludeRoot);
  const d=await api('entries?path='+encodeURIComponent(path));
  if(request!==excludeRequest||!$('exclude-dialog').open)return;
  if(path===excludeRoot)excludeRoot=d.path;else if(d.path!==excludeRoot)FolderPaths.relative(d.path,excludeRoot);
  excludePath=d.path;$('exclude-path').value=d.path;$('exclude-up').disabled=d.path===excludeRoot;list.replaceChildren();
  if(!d.entries.length)list.append(el('div','empty','Нет файлов и папок.'));
  for(const entry of d.entries){
   const full=FolderPaths.join(d.path,entry.name),relative=FolderPaths.relative(full,excludeRoot)+(entry.dir?'/':'');
   const row=el('div','folder-row'),check=el('input');check.type='checkbox';check.setAttribute('aria-label','Исключить '+entry.name);
   check.checked=excludePending.includes(relative)||exclusionAncestor(relative);check.disabled=exclusionAncestor(relative);
   check.onchange=()=>{
    if(check.checked&&!excludePending.includes(relative)){
     if(excludePending.length>=200){check.checked=false;alert('Можно исключить до 200 элементов.');return}
     excludePending.push(relative);
    }else if(!check.checked){excludePending=excludePending.filter(p=>p!==relative)}
    renderExcludeCount()
   };
   const item=btn((entry.dir?'📁 ':'📄 ')+entry.name,()=>entry.dir?safe(()=>loadExclusions(full)):(check.disabled?null:(check.checked=!check.checked,check.onchange())),'secondary');
   row.append(check,item);list.append(row);
  }
  if(d.truncated)list.append(el('div','empty','Показаны первые 2000 элементов. Остальные можно указать вручную.'));
  $('exclude-apply').disabled=false;
 }catch(e){if(request===excludeRequest&&$('exclude-dialog').open){list.replaceChildren(diagnostic(el('div','empty notice error'),e.message));throw e}}
}
async function openExclusions(){
 const f=$('job-form'),source=f.elements.source.value.trim(),target=f.elements.target.value.trim();
 const paths=[...new Set([source,target].filter(Boolean))];if(!paths.length)throw Error('Сначала укажите источник или назначение.');
 excludePending=exclusionLines(f.elements.exclude_paths.value);const select=$('exclude-side');
 select.replaceChildren(...paths.map(p=>{const o=el('option','',p);o.value=p;return o}));
 excludeRoot=paths[0];select.value=excludeRoot;renderExcludeCount();$('exclude-dialog').showModal();await loadExclusions(excludeRoot)
}
$('exclude-open').onclick=()=>safe(openExclusions);
$('job-form').elements.exclude_paths.oninput=exclusionSummary;
$('exclude-side').onchange=()=>{excludeRoot=$('exclude-side').value;safe(()=>loadExclusions(excludeRoot))};
$('exclude-up').onclick=()=>safe(()=>{if(!excludePath||excludePath===excludeRoot)return;const relative=FolderPaths.relative(excludePath,excludeRoot),i=relative.lastIndexOf('/');return loadExclusions(i<0?excludeRoot:FolderPaths.join(excludeRoot,relative.slice(0,i)))});
$('exclude-dialog').addEventListener('close',()=>{excludeRequest++});
$('exclude-apply').onclick=()=>{$('job-form').elements.exclude_paths.value=excludePending.sort().join('\n');exclusionSummary();$('exclude-dialog').close()};
function jobData(f){
 const data=autoData(f,Object.fromEntries(new FormData(f)));
 data.exclusions=exclusionLines(f.elements.exclude_paths.value);delete data.exclude_paths;return data
}
function modeDescription(v){return v==='copy'?'Копирует новые и изменённые файлы. Лишние файлы назначения сохраняются.':v==='sync'?'Назначение становится зеркалом источника: лишние файлы могут удаляться. Пустой источник блокируется.':'Изменения распространяются в обе стороны. Перед первым запуском кнопка «Проверить» подготовит защитные маркеры RCLONE_TEST и выполнит Dry Run. После ошибки расписание выключается.'}
function limitHint(prefix){
 const form=$(prefix+'-form'),mode=form.elements.mode.value,input=form.elements.max_delete;
 const copy=mode==='copy';$(prefix+'-limits').hidden=copy;input.disabled=copy;
 if(copy)return;
 const percent=mode==='bisync';
 $(prefix+'-limit-summary').textContent='Защита от массового удаления · '+input.value+(percent?'%':' файлов');
 $(prefix+'-limit-label').textContent=percent?'Лимит удалений (%)':'Лимит удалений (файлов за запуск)';
 $(prefix+'-limit-help').textContent=percent?'Если с одной стороны исчезнет больше указанного процента файлов, Bisync остановится, чтобы массовое удаление не распространилось. Не защищает от перезаписи при первом запуске.':'Если удалений больше лимита, Sync остановится. Часть файлов может быть удалена до остановки.';
}
function setAuto(prefix,j){
 const f=$(prefix+'-form'),v=j||{};
 f.elements.trigger_mode.value=triggerModeFor(v);f.elements.google_docs.value=v.google_docs||'export';
 f.elements.watch_delay.value=v.watch_delay||10;f.elements.drive_interval.value=v.drive_interval||30;
}
function autoUi(prefix){
 const f=$(prefix+'-form'),source=prefix==='batch'?batchRoot:f.elements.source.value.trim(),target=f.elements.target.value.trim();
 const paths=f.elements.mode.value==='bisync'?[source,target]:[source];
 const isDrive=path=>state.remotes.some(r=>r.type==='drive'&&path.startsWith(r.name+':'));
 const docAvailable=(isDrive(source)&&target.startsWith('/'))||(f.elements.mode.value==='bisync'&&source.startsWith('/')&&isDrive(target));
 $(prefix+'-google-docs').hidden=!docAvailable;f.elements.google_docs.disabled=!docAvailable;
 const local=paths.some(p=>p.startsWith('/')),clouds=state.remotes.filter(r=>paths.some(p=>p.startsWith(r.name+':')));
 const direct=r=>r.type==='drive'&&r.watch_drive!==false,drive=clouds.some(direct),others=clouds.filter(r=>!direct(r)),cloud=clouds.length>0;
 const mode=f.elements.trigger_mode.value||'schedule',watch=mode!=='schedule',periodic=mode!=='changes';
 $(prefix+'-watch-options').hidden=!watch;
 $(prefix+'-drive-interval').hidden=!cloud;
 $(prefix+'-schedule-interval').hidden=!periodic;
 f.elements.watch_delay.disabled=!watch;f.elements.drive_interval.disabled=!watch||!cloud;f.elements.interval.disabled=!periodic;
 const sides=[];if(local)sides.push('локальный диск');if(drive)sides.push('Google Drive');if(others.length)sides.push(others.map(r=>r.name).join(', '));
 $(prefix+'-auto-help').textContent=sides.length?'Отслеживание: '+sides.join(' и ')+'.'+(f.elements.mode.value==='bisync'?'':' Только источник.'):'Для отслеживания выберите локальный или облачный источник; в Bisync доступны обе стороны.';
 if(watch&&others.length)$(prefix+'-auto-help').textContent+=' Облако: периодическое сравнение метаданных выбранной папки; для больших хранилищ увеличьте интервал.';
}
function autoData(f,data){
 data.trigger_mode=f.elements.trigger_mode.value||'schedule';data.google_docs=f.elements.google_docs.disabled?'export':(f.elements.google_docs.value||'export');
 for(const [key,def,min,max] of [['watch_delay',10,5,300],['drive_interval',30,15,600],['interval',60,5,43200]]){
  const field=f.elements[key],value=field.value,n=Number(value);
  // Hidden fields must not prevent saving, but keep valid prior values for
  // switching modes later. Active fields are validated by the form and API.
  data[key]=field.disabled&&(!Number.isInteger(n)||n<min||n>max)?def:(value||def)
 }
 return data
}
function modeHint(){$('mode-hint').textContent=modeDescription($('job-form').elements.mode.value);limitHint('job');autoUi('job')}

async function checkRemote(remote){
 if(checkingRemote!==null)return;
 checkingRemote=remote.name;render();notice('Проверяем доступ к '+remote.name+'…');
 try{
  await api('dirs?path='+encodeURIComponent(remote.name+':'));
  notice(remote.name+': доступ к корневому каталогу подтверждён.');
 }catch(e){notice(remote.name+': '+e.message,true)}
 finally{checkingRemote=null;render()}
}
function roots(){return [...state.roots,...state.remotes.map(r=>r.name+':')]}
function rootFor(path){return roots().filter(r=>path===r||path.startsWith(FolderPaths.prefix(r))).sort((a,b)=>b.length-a.length)[0]||''}
function batchRow(path,target,onRemove){
 const row=el('div','batch-item'),paths=el('div','paths');
 paths.append(el('span','',path));if(target)paths.append(el('span','','→ '+target));
 row.append(paths,btn('✕',onRemove,'quiet'));return row
}
function renderBatch(){
 const f=$('batch-form'),list=$('batch-selected'),target=f.elements.target.value.trim();list.replaceChildren();
 const count=batchSources.length;
 if(!count)list.append(el('div','empty','Выберите одну или несколько папок.'));
 for(const path of batchSources){
  const destination=target?FolderPaths.join(target,FolderPaths.relative(path,batchRoot)):'';
  list.append(batchRow(path,destination,()=>{batchSources=batchSources.filter(p=>p!==path);renderBatch()}));
 }
 $('batch-sources').textContent=count?'Выбрать папки ('+count+')':'Выбрать папки';
 $('batch-clear').disabled=!count||batchSaving;
 $('batch-submit').disabled=!count||!target||batchSaving;
 $('batch-submit').textContent=batchSaving?'Создаём…':'Создать задания ('+count+')';
 $('batch-mode-hint').textContent=modeDescription(f.elements.mode.value);limitHint('batch');autoUi('batch');
}
async function openBatch(root='',choose=false){
 if(batchSaving)return;
 const f=$('batch-form');f.reset();setAuto('batch');$('batch-limits').open=false;batchRoot=root||(state.remotes[0]?state.remotes[0].name+':':roots()[0])||'';
 batchSources=[];$('batch-error').hidden=true;renderBatch();$('batch-dialog').showModal();
 if(choose)await browse('batch_sources',batchRoot);
}
function renderPending(){
 const list=$('browse-picked');list.replaceChildren();
 const selected=pendingSources.length>0;
 for(const path of pendingSources)list.append(batchRow(path,'',()=>{pendingSources=pendingSources.filter(p=>p!==path);renderPending()}));
 $('browse-count').textContent='Папок: '+pendingSources.length+' / 30';
 $('browse-root').disabled=selected;
 $('browse-clear').disabled=!selected;
 $('browse-select').disabled=!selected||!browsePath;
 $('browse-list').querySelectorAll('input[data-folder]').forEach(c=>{c.checked=pendingSources.includes(c.dataset.folder)});
}
async function browse(field,value){
 browseField=field;const multi=field==='batch_sources';const available=roots();const select=$('browse-root');
 select.replaceChildren(...available.map(r=>{const o=el('option','',r);o.value=r;return o}));
 let p=value||available[0];if(!p)throw Error('Нет доступных каталогов.');
 if(multi){pendingSources=batchSources.slice();pendingRoot=batchRoot||rootFor(p)||available[0];p=pendingRoot}
 select.value=rootFor(p)||available[0];select.disabled=multi&&pendingSources.length>0;
 $('browse-multi').hidden=!multi;$('browse-select').hidden=!field;$('browse-select').textContent=multi?'Выбрать отмеченное':'Выбрать каталог';
 $('browse-dialog').showModal();await loadDirs(p);
}
async function loadDirs(path){
 const request=++browseRequest,multi=browseField==='batch_sources';browsePath='';
 $('browse-path').value=path;$('browse-list').replaceChildren(el('div','empty','Загрузка…'));
 $('browse-select').disabled=true;$('mkdir-submit').disabled=true;
 try{
  if(multi&&pendingSources.length&&rootFor(path)!==pendingRoot)throw Error('Сначала очистите выбор, чтобы сменить хранилище.');
  const d=await api('dirs?path='+encodeURIComponent(path));
  if(request!==browseRequest||!$('browse-dialog').open)return;
  const root=rootFor(d.path);if(!root)throw Error('Каталог вне доступных хранилищ.');
  if(multi&&pendingSources.length&&root!==pendingRoot)throw Error('Сначала очистите выбор, чтобы сменить хранилище.');
  browsePath=d.path;$('browse-path').value=d.path;$('browse-root').value=root;
  if(multi&&!pendingSources.length)pendingRoot=root;
  const list=$('browse-list');list.replaceChildren();if(!d.dirs.length)list.append(el('div','empty','Нет подкаталогов.'));
  for(const n of d.dirs){
   const path=FolderPaths.join(d.path,n),open=btn('📁 '+n,()=>loadDirs(path),'secondary');
   if(!multi){list.append(open);continue}
   const row=el('div','folder-row'),check=el('input');check.type='checkbox';check.dataset.folder=path;check.setAttribute('aria-label','Выбрать '+n);check.checked=pendingSources.includes(path);
   check.onchange=()=>{
    try{FolderPaths.relative(path,pendingRoot);pendingSources=check.checked?FolderPaths.add(pendingSources,path):pendingSources.filter(p=>p!==path);renderPending()}
    catch(e){check.checked=pendingSources.includes(path);alert(e.message)}
   };
   row.append(check,open);list.append(row);
  }
  if(d.truncated)list.append(el('div','empty','Показаны первые 2000 каталогов.'));
  $('browse-select').disabled=false;$('mkdir-submit').disabled=false;if(multi)renderPending()
 }catch(e){
  if(request!==browseRequest||!$('browse-dialog').open)return;
  $('browse-list').replaceChildren(diagnostic(el('div','empty notice error'),e.message));if(multi)renderPending();throw e
 }
}
$('drive-open').onclick=()=>safe(()=>openSetup());
$('local-open').onclick=()=>safe(()=>browse(null,state.roots[0]));
$('import-open').onclick=()=>{$('import-form').reset();$('import-dialog').showModal()};
$('job-new').onclick=()=>chooseJobKind();
$('batch-sources').onclick=()=>safe(()=>browse('batch_sources',batchRoot));
$('batch-target').onclick=()=>safe(()=>browse('batch_target',$('batch-form').elements.target.value||state.roots[0]));
$('batch-clear').onclick=()=>{batchSources=[];renderBatch()};
$('batch-form').elements.target.oninput=renderBatch;
$('batch-form').elements.mode.onchange=renderBatch;
$('batch-dialog').addEventListener('cancel',e=>{if(batchSaving)e.preventDefault()});
$('batch-form').onsubmit=e=>{
 e.preventDefault();if(batchSaving||!batchSources.length)return;
 const f=e.currentTarget,data=autoData(f,Object.fromEntries(new FormData(f)));
 data.target=data.target.trim();data.source_root=batchRoot;data.sources=batchSources.slice();
 if(!confirm('Создать '+data.sources.length+' заданий и недостающие папки назначения? Файлы пока не синхронизируются.'))return;
 batchSaving=true;$('batch-error').hidden=true;renderBatch();
 for(const control of f.querySelectorAll('input,select,button'))control.disabled=true;
 safe(async()=>{
  try{
   const result=await api('jobs/batch',data);
   $('batch-dialog').close();notice('Создано заданий: '+result.jobs.length+'. Нажмите «Проверить» у каждого задания.');await refresh();
  }catch(err){
   const n=$('batch-error');n.hidden=false;diagnostic(n,err.message+' Если создание каталогов началось, пустые каталоги могли сохраниться.');
  }finally{batchSaving=false;for(const control of f.querySelectorAll('input,select,button'))control.disabled=false;renderBatch()}
 });
};
$('job-form').elements.mode.onchange=modeHint;
$('job-form').elements.source.oninput=()=>autoUi('job');
$('job-form').elements.target.oninput=()=>autoUi('job');
for(const prefix of ['job','batch'])$(prefix+'-form').elements.trigger_mode.onchange=()=>autoUi(prefix);
$('job-form').elements.max_delete.oninput=()=>limitHint('job');
$('batch-form').elements.max_delete.oninput=()=>limitHint('batch');
$('log-close').onclick=()=>{logId=null;$('log-panel').hidden=true};
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>{const dialog=b.closest('dialog');if(dialog.id!=='batch-dialog'||!batchSaving)dialog.close()});
document.querySelectorAll('.browse').forEach(b=>b.onclick=()=>safe(()=>browse(b.dataset.field,$('job-form').elements[b.dataset.field].value)));
$('browse-root').onchange=()=>safe(()=>loadDirs($('browse-root').value));
$('browse-go').onclick=()=>safe(()=>loadDirs($('browse-path').value));
$('browse-up').onclick=()=>safe(()=>{const base=$('browse-root').value;if(!browsePath)return loadDirs(base);if(browsePath===base)return;const p=browsePath.lastIndexOf('/');let parent=p<0?base:browsePath.slice(0,p);if(parent!==base&&!parent.startsWith(FolderPaths.prefix(base)))parent=base;return loadDirs(parent)});
$('browse-clear').onclick=()=>{pendingSources=[];pendingRoot=$('browse-root').value;renderPending()};
$('browse-dialog').addEventListener('close',()=>{browseRequest++});
$('browse-select').onclick=()=>{
 if(!browsePath)return;
 if(browseField==='batch_sources'){batchRoot=pendingRoot;batchSources=pendingSources.slice();renderBatch()}
 else if(browseField==='batch_target'){$('batch-form').elements.target.value=browsePath;renderBatch()}
 else if(browseField){$('job-form').elements[browseField].value=browsePath;autoUi('job')}
 $('browse-dialog').close();
};

$('config-file').onchange=()=>safe(async()=>{const f=$('config-file').files[0];if(f){if(f.size>900000)throw Error('Файл слишком большой');$('import-form').elements.config.value=await f.text()}});
for(const [id,path,msg] of [['import-form','import','Конфигурация импортирована.'],['job-form','job','Задание сохранено.']]){$(id).onsubmit=e=>{e.preventDefault();const f=e.currentTarget,submit=f.querySelector('[type=submit]'),data=path==='job'?jobData(f):Object.fromEntries(new FormData(f));if(path==='job'&&editingJob?.initialized&&(JSON.stringify([...data.exclusions].sort())!==JSON.stringify([...(editingJob.exclusions||[])].sort())||data.google_docs!==(editingJob.google_docs||'export'))&&!confirm('Изменение исключений или режима Google Документов требует новой проверки и инициализации Bisync. Автосинхронизация будет приостановлена. Продолжить?'))return;safe(async()=>{submit.disabled=true;try{await post(path,data,msg);f.reset();f.closest('dialog').close()}catch(e){alert(e.message)}finally{submit.disabled=false}})}}
// The configuration wizard uses only the app API, never a desktop executable.
async function openSetup(remote=null){
 editingRemote=remote;setupKey='';
 if(setupBusy()){$('drive-form').hidden=true;$('setup-stage').hidden=false;$('setup-title').textContent='Подключение: '+state.setup.name;$('drive-dialog').showModal();renderSetup(state.setup);return;}
 const form=$('drive-form');form.reset();form.hidden=false;$('setup-stage').hidden=true;
 $('setup-title').textContent=remote?'Настройки: '+remote.name:'Подключить хранилище';
 if(!providers.length)providers=await api('providers');
 const priority=['drive','onedrive','dropbox','yandex','icloud','iclouddrive','pcloud','box','mega','webdav','s3','b2','azureblob','gcs','sftp','smb','ftp','jottacloud','hidrive','protondrive'];
 const pretty={drive:'Google Drive',onedrive:'Microsoft OneDrive',dropbox:'Dropbox',s3:'S3 / совместимые хранилища',webdav:'WebDAV',sftp:'SFTP',ftp:'FTP',b2:'Backblaze B2',mega:'MEGA',pcloud:'pCloud',box:'Box',yandex:'Яндекс Диск',icloud:'iCloud Drive',iclouddrive:'iCloud Drive',azureblob:'Azure Blob Storage',gcs:'Google Cloud Storage',smb:'SMB / Samba',protondrive:'Proton Drive',hidrive:'HiDrive',jottacloud:'Jottacloud'};
 const options=[...providers].sort((a,b)=>(priority.includes(a.name)?priority.indexOf(a.name):100)-(priority.includes(b.name)?priority.indexOf(b.name):100)||a.name.localeCompare(b.name));
 form.elements.backend.replaceChildren(...options.map(p=>{const o=el('option','',pretty[p.name]||p.description+' ('+p.name+')');o.value=p.name;return o}));
 form.elements.backend.value=remote?remote.type:'drive';
 form.elements.backend.disabled=!!remote;
 form.elements.name.value=remote?remote.name:'';form.elements.name.readOnly=!!remote;
 form.elements.redirect.value=RedirectURI.preferred(location.href,redirectPreference());
 updateMethod();$('drive-dialog').showModal();
}
function updateMethod(){
 const f=$('drive-form'),google=f.elements.backend.value==='drive',web=google&&f.elements.method.value==='web';
 $('google-settings').hidden=!google;
 const backend=f.elements.backend.value;
 const hints={
  onedrive:'Вход через аккаунт Microsoft. Для рабочих и учебных аккаунтов может потребоваться разрешение администратора.',
  dropbox:'Войдите в Dropbox и разрешите доступ. При необходимости собственный OAuth-клиент можно указать в расширенных настройках.',
  box:'Вход через Box. Организация может ограничивать сторонние приложения.',
  pcloud:'Вход в pCloud через браузер. Учтите регион аккаунта и адрес сервера, если мастер спросит.',
  yandex:'Вход через Яндекс ID и разрешение доступа к Диску.',
  iclouddrive:'Понадобятся Apple ID, пароль и двухфакторное подтверждение. Возможна повторная авторизация.',
  icloud:'Понадобятся Apple ID, пароль и двухфакторное подтверждение. Возможна повторная авторизация.',
  webdav:'Для Nextcloud и других WebDAV-серверов: URL WebDAV, логин и пароль приложения, если требуется.',
  s3:'Выберите совместимый сервис, регион и endpoint, затем укажите ключи доступа (или поддерживаемый способ авторизации).',
  sftp:'Адрес SSH-сервера, имя пользователя и способ аутентификации. Проверьте ключ сервера.',
  smb:'Адрес SMB-сервера, имя пользователя и пароль. Выберите общую папку после подключения.'
 };
 const providerHint=$('provider-hint');providerHint.hidden=google;providerHint.textContent=hints[backend]||'Мастер задаст необходимые параметры подключения. Все шаги выполняются в веб-интерфейсе.';

 $('redirect-label').hidden=!web;
 $('advanced-label').hidden=web;
 $('setup-method-hint').textContent=web?'Создайте OAuth-клиент типа Web application в Google Cloud, добавьте указанный Redirect URI и введите его ID и Secret. Для HTTPS-адреса HA возврат выполняется автоматически.':'Создайте в Google Cloud OAuth-клиент типа Desktop app. Нужен Client ID и Secret: общий клиент rclone выводится из эксплуатации. Затем войдите в Google и перенесите адрес возврата. Терминал не нужен.';
 const required=web||(google&&!editingRemote&&!f.elements.advanced.checked);f.elements.client_id.required=required;f.elements.client_secret.required=required;
 $('client-fields').hidden=!google;
}
$('drive-form').elements.backend.onchange=updateMethod;
$('drive-form').elements.method.onchange=updateMethod;
$('drive-form').elements.advanced.onchange=updateMethod;
$('reset-redirect').onclick=()=>{try{localStorage.removeItem(REDIRECT_ORIGIN_KEY)}catch{}$('drive-form').elements.redirect.value=RedirectURI.current(location.href).href};
$('copy-redirect').onclick=async()=>{try{const uri=normalizeRedirect();const f=$('drive-form').elements.redirect;f.select();try{await navigator.clipboard.writeText(uri)}catch{document.execCommand('copy')}}catch(e){alert(e.message)}};
$('drive-form').elements.redirect.onchange=()=>{try{normalizeRedirect()}catch{/* User may still be editing; validate explicitly on copy or submit. */}};
function setupError(message){const target=$('setup-stage');const prior=target.querySelector('.setup-error');if(prior)prior.remove();const n=diagnostic(el('div','notice error setup-error'),message);target.prepend(n)}
async function setupRequest(path,body){
 if(setupSubmitting)return;setupSubmitting=true;
 try{const response=await api(path,body);if(response&&response.phase){state.setup=response;setupKey='';renderSetup(response)}await refresh();return true}
 catch(e){setupError(e.message);return false}
 finally{setupSubmitting=false}
}
$('drive-form').onsubmit=e=>{
 e.preventDefault();const f=e.currentTarget;
 const data={name:f.elements.name.value,backend:f.elements.backend.value,client_id:f.elements.client_id.value,client_secret:f.elements.client_secret.value,redirect:f.elements.redirect.value,advanced:f.elements.advanced.checked,replace:!!editingRemote};
 if(editingRemote&&!confirm('Настройки хранилища будут обновлены. Связанные задания потребуют новой проверки Dry Run. Продолжить?'))return;
 const direct=data.backend==='drive'&&f.elements.method.value==='web';
 if(direct){try{data.redirect=normalizeRedirect()}catch(err){alert(err.message);return;}}
 f.hidden=true;$('setup-stage').hidden=false;$('setup-stage').replaceChildren(el('p','muted','Подготовка подключения…'));setupKey='';
 setupRequest(direct?'setup/google-web':'setup/start',data).then(ok=>{if(!ok){f.hidden=false;}})
};
function stopOAuthWatch(){if(oauthWatch!==null){clearInterval(oauthWatch);oauthWatch=null}}
// Best-effort recovery of a same-origin popup if HA rejected the redirect.
// Browsers may sever the reference at Google; the paste form is always available.
function openWebOAuth(event,s){
 let authorization,redirect,expected;
 try{authorization=new URL(s.auth_url);redirect=authorization.searchParams.get('redirect_uri');expected=authorization.searchParams.get('state');if(authorization.protocol!=='https:'||authorization.hostname!=='accounts.google.com'||!redirect||!expected)return;if(new URL(redirect).origin!==location.origin)return;}catch{return;}
 let popup;
 try{popup=window.open('about:blank','_blank');if(!popup)return;popup.opener=null;popup.location.replace(authorization.href);}catch{try{popup?.close()}catch{}return;}
 event.preventDefault();stopOAuthWatch();
 const start=Date.now();
 oauthWatch=setInterval(()=>{
  if(!state.setup||state.setup.id!==s.id||state.setup.phase!=='web_oauth'||Date.now()-start>900000){stopOAuthWatch();return;}
  try{
   if(popup.closed){stopOAuthWatch();return;}
   const uri=popup.location.href;
   if(!RedirectURI.matchesReturn(uri,redirect,expected))return;
   stopOAuthWatch();
   if(setupSubmitting)return;
   setupRequest('setup/web-callback',{id:s.id,url:uri}).then(ok=>{if(ok&&state.setup?.phase==='done'){try{popup.close()}catch{}}});
  }catch{/* Still on a cross-origin Google page; do not inspect anything else. */}
 },500);
}
function renderSetup(s){
 if(!s)return;
 const key=JSON.stringify(s);if(key===setupKey)return;setupKey=key;
 $('setup-title').textContent='Подключение: '+s.name;$('drive-form').hidden=true;
 const target=$('setup-stage');target.hidden=false;target.replaceChildren();
 if(s.error)target.append(diagnostic(el('div','notice error'),s.error));
 if(['working','exchanging','cancelling'].includes(s.phase)){target.append(el('p','muted',s.phase==='cancelling'?'Отмена…':'Rclone выполняет подключение…'));return;}
 if(s.phase==='done'){target.append(el('p','hint','Настройки хранилища сохранены. Нажмите «Проверить» в списке хранилищ, чтобы подтвердить доступ к файлам.'),btn('Готово',()=>{$('drive-dialog').close()},'primary'));return;}
 if(s.phase==='error'){target.append(btn('Закрыть',()=>{$('drive-dialog').close()},'secondary'));return;}
 if(s.phase==='question'){
  const q=s.question,f=el('form');const label=el('label','',q.name);
  if(q.help)label.append(el('span','wizard-help',q.help));
  let input;
  if((q.exclusive&&q.examples.length)||q.type==='bool'){
   input=el('select');const choices=q.examples.length?q.examples:[{value:'true',help:'Да'},{value:'false',help:'Нет'}];
   for(const c of choices){const o=el('option','',c.value+' — '+c.help);o.value=c.value;input.append(o)}
   if(q.default!==undefined)input.value=q.default;
  }else{
   input=el('input');input.type=q.secret?'password':'text';input.autocomplete='off';input.value=q.default||'';input.required=q.required;
   if(q.examples.length){const dl=el('datalist');dl.id='wizard-examples';for(const c of q.examples){const o=el('option');o.value=c.value;o.label=c.help;dl.append(o)}input.setAttribute('list',dl.id);f.append(dl)}
  }
  label.append(input);f.append(label);
  const next=el('button','','Продолжить');next.type='submit';f.append(next);
  f.onsubmit=e=>{e.preventDefault();next.disabled=true;setupRequest('setup/answer',{id:s.id,value:input.value}).finally(()=>{next.disabled=false})};target.append(f);return;
 }
 if(s.phase==='oauth'||s.phase==='web_oauth'){
  const web=s.phase==='web_oauth';
  target.append(el('p','',web?'Откройте страницу Google, войдите и предоставьте доступ. Приложение попытается завершить подключение автоматически.':'Откройте страницу провайдера и разрешите доступ. Когда браузер перейдёт на локальный адрес 127.0.0.1:53682 (страница может не открыться), скопируйте полный адрес из адресной строки и вставьте ниже. Не отправляйте его никому.'));
  const a=el('a','oauth-link','Войти и разрешить доступ');a.href=s.auth_url;a.target='_blank';a.rel='noopener noreferrer';
  if(web)a.addEventListener('click',event=>openWebOAuth(event,s));target.append(a);
  if(web)target.append(el('div','hint','Если после входа Home Assistant показывает 401: Unauthorized, не закрывайте вкладку. Скопируйте её полный адрес (с code и state) из адресной строки и вставьте ниже. Не публикуйте этот адрес. Это завершит авторизацию через действующий сеанс приложения.'));
  const f=el('form');const label=el('label','',web?'Адрес возврата при ошибке 401':'Адрес возврата из браузера');const input=el('input');input.type='url';input.required=true;input.autocomplete='off';input.spellcheck=false;input.placeholder=web?'https://…/oauth-callback?state=…&code=…':'http://127.0.0.1:53682/?code=…&state=…';label.append(input);f.append(label);const next=el('button','','Завершить подключение');next.type='submit';f.append(next);
  f.onsubmit=e=>{e.preventDefault();next.disabled=true;stopOAuthWatch();setupRequest(web?'setup/web-callback':'setup/callback',{id:s.id,url:input.value}).finally(()=>{next.disabled=false})};target.append(f)
 }
}
async function closeSetup(){
 if(setupBusy()){
  if(!confirm('Прервать подключение хранилища?'))return;
  await api('setup/cancel',{id:state.setup.id});await refresh();
 }
 stopOAuthWatch();$('drive-dialog').close();$('drive-form').reset();
}
$('setup-close').onclick=()=>safe(closeSetup);
$('setup-form-cancel').onclick=()=>safe(closeSetup);
$('drive-dialog').addEventListener('cancel',e=>{e.preventDefault();safe(closeSetup)});
$('mkdir-form').onsubmit=e=>{e.preventDefault();safe(async()=>{if(!browsePath)return;const b=$('mkdir-submit');b.disabled=true;try{const d=await api('mkdir',{path:browsePath,name:$('mkdir-name').value.trim()});$('mkdir-name').value='';await loadDirs(d.path)}catch(err){const list=$('browse-list');list.querySelector('.mkdir-error')?.remove();list.prepend(diagnostic(el('div','notice error mkdir-error'),err.message))}finally{b.disabled=!browsePath}})};
safe(refresh);setInterval(()=>safe(refresh),3000);
