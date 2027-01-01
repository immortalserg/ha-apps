'use strict';
const $=id=>document.getElementById(id);
let state={jobs:[],remotes:[],roots:[],active:null}, logId=null, browseField=null, browsePath='', refreshing=false;
const statuses={new:'Новое',running:'Выполняется',preview_ok:'Пробный запуск успешен',success:'Успешно',error:'Ошибка',cancelled:'Остановлено',interrupted:'Прервано'};
const modes={copy:'Copy',sync:'Sync',bisync:'Bisync'};
function el(tag, cls, txt){const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n}
function btn(txt, fn, cls='secondary', disabled=false){const b=el('button',cls,txt);b.type='button';b.disabled=disabled;b.addEventListener('click',()=>safe(fn));return b}
function notice(msg, err=false){$('notice').hidden=false;$('notice').textContent=msg;$('notice').className='notice'+(err?' error':'');}
async function safe(fn){try{await fn()}catch(e){notice(e.message,true)}}
async function api(path,data){const options=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Rclone-Sync':'1'},body:JSON.stringify(data)};const r=await fetch('./api/'+path,options);const value=await r.json();if(!r.ok)throw Error(value.error||'Ошибка запроса');return value}
async function post(path,data,msg){await api(path,data);if(msg)notice(msg);await refresh()}
function date(v){if(!v)return '—';return new Date(typeof v==='number'?v*1000:v).toLocaleString()}
function render(){
 $('remote-count').textContent=state.remotes.length;
 $('job-count').textContent=state.jobs.length;
 $('schedule-count').textContent=state.jobs.filter(j=>j.enabled).length;
 $('activity').textContent=state.active?'● Выполняется':'● Готов';
 const r=$('remotes');r.replaceChildren();
 if(!state.remotes.length)r.append(el('div','empty','Нет подключённых хранилищ.'));
 for(const remote of state.remotes){const row=el('div','entry'),top=el('div','top'),text=el('div');text.append(el('div','entry-title',remote.name),el('div','remote-type',remote.type));const actions=el('div','actions');actions.append(btn('Обзор',()=>browse(null,remote.name+':'),'secondary',!!state.active),btn('Удалить',async()=>{if(confirm('Удалить настройки хранилища '+remote.name+'? Файлы в облаке не удаляются.'))await post('remove_remote',{name:remote.name},'Хранилище удалено.')},'danger',!!state.active));top.append(text,actions);row.append(top);r.append(row)}
 const jobs=$('jobs');jobs.replaceChildren();
 if(!state.jobs.length)jobs.append(el('div','empty','Создайте задание и проверьте его в режиме Dry Run.'));
 for(const j of state.jobs){
  const row=el('article','entry'),top=el('div','top'),text=el('div');text.append(el('div','entry-title',j.name),el('div','entry-meta',modes[j.mode]+' · каждые '+j.interval+' мин'+(j.enabled?' · расписание включено':' · расписание выключено')));top.append(text,el('div','pill'+(['error','cancelled','interrupted'].includes(j.status)?' error':''),statuses[j.status]||j.status));row.append(top);
  const paths=el('div','paths');paths.append(el('span','',j.source),el('span','',(j.mode==='bisync'?'↔':'→')+' '+j.target));row.append(paths);
  row.append(el('div','entry-meta','Последний запуск: '+date(j.last_run)+(j.enabled?' · следующий: '+date(j.next_run):'')+(j.mode==='bisync'?(j.initialized?' · Bisync готов':' · Требуется инициализация'):'')));
  const a=el('div','job-actions'),busy=!!state.active;
  a.append(btn('Dry Run',()=>run(j,'preview'),'secondary',busy),btn('Запустить',()=>run(j,'run'),'primary',busy||!j.previewed||(j.mode==='bisync'&&!j.initialized)));
  if(j.mode==='bisync'&&!j.initialized)a.append(btn('Подготовить маркеры',async()=>{if(confirm('Создать пустой защитный файл RCLONE_TEST в обоих каталогах, если его ещё нет?'))await post('markers',{id:j.id},'Маркеры готовы. Выполните Dry Run.')},'secondary',busy),btn('Инициализация',()=>run(j,'initialize'),'secondary',busy||!j.previewed));
  if(state.active===j.id)a.append(btn('Остановить',()=>post('stop',{},'Остановка…'),'danger'));
  a.append(btn(j.enabled?'Выключить расписание':'Включить расписание',async()=>{if(j.enabled||confirm('Включить автоматические запуски? Изменения и удаления будут выполняться без ручного подтверждения.'))await post('schedule',{id:j.id,enabled:!j.enabled})},'secondary',!j.enabled&&(busy||!j.previewed||(j.mode==='bisync'&&!j.initialized))),btn('Журнал',()=>openLog(j)),btn('Изменить',()=>openJob(j),'secondary',busy),btn('Удалить',async()=>{if(confirm('Удалить только задание? Файлы не удаляются.'))await post('delete_job',{id:j.id},'Задание удалено.')},'danger',busy));
  row.append(a);jobs.append(row)
 }
 $('job-new').disabled=!!state.active;$('drive-open').disabled=!!state.active;$('import-open').disabled=!!state.active;
}
async function refresh(){if(refreshing)return;refreshing=true;try{state=await api('state');render();if(logId){if(!state.jobs.some(j=>j.id===logId)){logId=null;$('log-panel').hidden=true}else await updateLog()}}finally{refreshing=false}}
async function run(j,kind){
 if(kind==='initialize'&&!confirm('Первичная Bisync объединит каталоги. При одинаковых именах rclone предпочитает более новую версию. Проверьте Dry Run и резервные копии. Продолжить?'))return;
 if(kind==='run'&&j.mode!=='copy'&&!confirm('Синхронизация может изменять и удалять файлы. Запустить?'))return;
 await post('start',{id:j.id,kind},kind==='preview'?'Пробный запуск начат.':'Задание запущено.');await openLog(j)
}
async function openLog(j){logId=j.id;$('log-title').textContent='Журнал: '+j.name;$('log-panel').hidden=false;await updateLog();$('log-panel').scrollIntoView({behavior:'smooth'})}
async function updateLog(){const data=await api('log?id='+encodeURIComponent(logId));const p=$('log-content');if(p.textContent!==data.text){p.textContent=data.text||'Журнал пока пуст.';p.scrollTop=p.scrollHeight}}
function openJob(j){const f=$('job-form');f.reset();$('job-title').textContent=j?'Изменить задание':'Новое задание';if(j)for(const k of ['id','name','mode','source','target','interval','max_delete'])f.elements[k].value=j[k];modeHint();$('job-dialog').showModal()}
function modeHint(){const v=$('job-form').elements.mode.value;$('mode-hint').textContent=v==='copy'?'Копирует новые и изменённые файлы. Лишние файлы назначения сохраняются.':v==='sync'?'Назначение становится зеркалом источника: лишние файлы могут удаляться. Пустой источник блокируется.':'Изменения распространяются в обе стороны. Перед первым запуском используйте кнопку «Подготовить маркеры» для создания RCLONE_TEST в обоих каталогах. После ошибки расписание выключается.'}
async function browse(field,value){browseField=field;const roots=[...state.roots,...state.remotes.map(r=>r.name+':')];const select=$('browse-root');select.replaceChildren(...roots.map(r=>{const o=el('option','',r);o.value=r;return o}));let p=value||roots[0];if(!p)throw Error('Нет доступных каталогов.');select.value=roots.find(r=>p===r||p.startsWith(r.endsWith(':')?r:r+'/'))||roots[0];$('browse-select').hidden=!field;$('browse-dialog').showModal();await loadDirs(p)}
async function loadDirs(path){$('browse-path').value=path;$('browse-list').replaceChildren(el('div','empty','Загрузка…'));$('browse-select').disabled=true;try{const d=await api('dirs?path='+encodeURIComponent(path));browsePath=d.path;$('browse-path').value=d.path;const list=$('browse-list');list.replaceChildren();if(!d.dirs.length)list.append(el('div','empty','Нет подкаталогов.'));for(const n of d.dirs){list.append(btn('📁 '+n,()=>loadDirs(d.path+(d.path.endsWith(':')||d.path.endsWith('/')?'':'/')+n),'secondary'))}if(d.truncated)list.append(el('div','empty','Показаны первые 2000 каталогов.'));$('browse-select').disabled=false}catch(e){$('browse-list').replaceChildren(el('div','empty',e.message));throw e}}
$('drive-open').onclick=()=>{$('drive-form').reset();$('drive-dialog').showModal()};
$('import-open').onclick=()=>{$('import-form').reset();$('import-dialog').showModal()};
$('job-new').onclick=()=>openJob();
$('job-form').elements.mode.onchange=modeHint;
$('log-close').onclick=()=>{logId=null;$('log-panel').hidden=true};
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
document.querySelectorAll('.browse').forEach(b=>b.onclick=()=>safe(()=>browse(b.dataset.field,$('job-form').elements[b.dataset.field].value)));
$('browse-root').onchange=()=>safe(()=>loadDirs($('browse-root').value));
$('browse-go').onclick=()=>safe(()=>loadDirs($('browse-path').value));
$('browse-up').onclick=()=>safe(()=>{let base=$('browse-root').value;if(browsePath===base)return;let p=browsePath.lastIndexOf('/');let parent=p<0?base:browsePath.slice(0,p);if(!parent.startsWith(base))parent=base;return loadDirs(parent)});
$('browse-select').onclick=()=>{if(browseField)$('job-form').elements[browseField].value=browsePath;$('browse-dialog').close()};
$('copy-command').onclick=()=>safe(async()=>{await navigator.clipboard.writeText('rclone authorize "drive"');notice('Команда скопирована.')});
$('config-file').onchange=()=>safe(async()=>{const f=$('config-file').files[0];if(f){if(f.size>900000)throw Error('Файл слишком большой');$('import-form').elements.config.value=await f.text()}});
for(const [id,path,msg] of [['drive-form','drive','Хранилище добавлено.'],['import-form','import','Конфигурация импортирована.'],['job-form','job','Задание сохранено.']]){$(id).onsubmit=e=>{e.preventDefault();const f=e.currentTarget,submit=f.querySelector('[type=submit]');safe(async()=>{submit.disabled=true;try{await post(path,Object.fromEntries(new FormData(f)),msg);f.reset();f.closest('dialog').close()}catch(e){alert(e.message)}finally{submit.disabled=false}})}}
safe(refresh);setInterval(()=>safe(refresh),3000);
