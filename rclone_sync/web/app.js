'use strict';
const $=id=>document.getElementById(id);
let state={jobs:[],remotes:[],roots:[],active:null,setup:null}, logId=null, browseField=null, browsePath='', refreshing=false;
let setupKey='', editingRemote=null, providers=[], setupSubmitting=false, oauthWatch=null, checkingRemote=null;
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
function render(){
 $('remote-count').textContent=state.remotes.length;
 $('job-count').textContent=state.jobs.length;
 $('schedule-count').textContent=state.jobs.filter(j=>j.enabled).length;
 $('activity').textContent=state.active?'● Выполняется':setupBusy()?'● Подключение хранилища':'● Готов';
 const r=$('remotes');r.replaceChildren();
 if(!state.remotes.length)r.append(el('div','empty','Нет подключённых хранилищ.'));
 for(const remote of state.remotes){const row=el('div','entry'),top=el('div','top'),text=el('div');text.append(el('div','entry-title',remote.name),el('div','remote-type',remote.type));const actions=el('div','actions');actions.append(btn(checkingRemote===remote.name?'Проверяем…':'Проверить',()=>checkRemote(remote),'secondary',!!state.active||setupBusy()||checkingRemote!==null),btn('Обзор',()=>browse(null,remote.name+':'),'secondary',!!state.active||setupBusy()),btn('Настроить',()=>openSetup(remote),'secondary',!!state.active||setupBusy()),btn('Удалить',async()=>{if(confirm('Удалить настройки хранилища '+remote.name+'? Файлы в облаке не удаляются.'))await post('remove_remote',{name:remote.name},'Хранилище удалено.')},'danger',!!state.active||setupBusy()));top.append(text,actions);row.append(top);r.append(row)}
 const jobs=$('jobs');jobs.replaceChildren();
 if(!state.jobs.length)jobs.append(el('div','empty','Создайте задание и проверьте его в режиме Dry Run.'));
 for(const j of state.jobs){
  const row=el('article','entry'),top=el('div','top'),text=el('div');text.append(el('div','entry-title',j.name),el('div','entry-meta',modes[j.mode]+' · каждые '+j.interval+' мин'+(j.enabled?' · расписание включено':' · расписание выключено')));top.append(text,el('div','pill'+(['error','cancelled','interrupted'].includes(j.status)?' error':''),statuses[j.status]||j.status));row.append(top);
  const paths=el('div','paths');paths.append(el('span','',j.source),el('span','',(j.mode==='bisync'?'↔':'→')+' '+j.target));row.append(paths);
  row.append(el('div','entry-meta','Последний запуск: '+date(j.last_run)+(j.enabled?' · следующий: '+date(j.next_run):'')+(j.mode==='bisync'?(j.initialized?' · Bisync готов':' · Требуется инициализация'):'')));
  const a=el('div','job-actions'),busy=!!state.active||setupBusy();
  a.append(btn('Dry Run',()=>run(j,'preview'),'secondary',busy),btn('Запустить',()=>run(j,'run'),'primary',busy||!j.previewed||(j.mode==='bisync'&&!j.initialized)));
  if(j.mode==='bisync'&&!j.initialized)a.append(btn('Подготовить маркеры',async()=>{if(confirm('Создать пустой защитный файл RCLONE_TEST в обоих каталогах, если его ещё нет?'))await post('markers',{id:j.id},'Маркеры готовы. Выполните Dry Run.')},'secondary',busy),btn('Инициализация',()=>run(j,'initialize'),'secondary',busy||!j.previewed));
  if(state.active===j.id)a.append(btn('Остановить',()=>post('stop',{},'Остановка…'),'danger'));
  a.append(btn(j.enabled?'Выключить расписание':'Включить расписание',async()=>{if(j.enabled||confirm('Включить автоматические запуски? Изменения и удаления будут выполняться без ручного подтверждения.'))await post('schedule',{id:j.id,enabled:!j.enabled})},'secondary',!j.enabled&&(busy||!j.previewed||(j.mode==='bisync'&&!j.initialized))),btn('Журнал',()=>openLog(j)),btn('Изменить',()=>openJob(j),'secondary',busy),btn('Удалить',async()=>{if(confirm('Удалить только задание? Файлы не удаляются.'))await post('delete_job',{id:j.id},'Задание удалено.')},'danger',busy));
  row.append(a);jobs.append(row)
 }
 $('job-new').disabled=!!state.active||setupBusy();$('drive-open').disabled=!!state.active;$('drive-open').textContent=setupBusy()?'Продолжить подключение':'+ Хранилище';$('import-open').disabled=!!state.active||setupBusy();$('local-open').disabled=!!state.active||setupBusy();
 if($('drive-dialog').open&&state.setup&&$('drive-form').hidden&&!setupSubmitting)renderSetup(state.setup);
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
async function checkRemote(remote){
 if(checkingRemote!==null)return;
 checkingRemote=remote.name;render();notice('Проверяем доступ к '+remote.name+'…');
 try{
  await api('dirs?path='+encodeURIComponent(remote.name+':'));
  notice(remote.name+': доступ к корневому каталогу подтверждён.');
 }catch(e){notice(remote.name+': '+e.message,true)}
 finally{checkingRemote=null;render()}
}
async function browse(field,value){browseField=field;const roots=[...state.roots,...state.remotes.map(r=>r.name+':')];const select=$('browse-root');select.replaceChildren(...roots.map(r=>{const o=el('option','',r);o.value=r;return o}));let p=value||roots[0];if(!p)throw Error('Нет доступных каталогов.');select.value=roots.find(r=>p===r||p.startsWith(r.endsWith(':')?r:r+'/'))||roots[0];$('browse-select').hidden=!field;$('browse-dialog').showModal();await loadDirs(p)}
async function loadDirs(path){browsePath='';$('browse-path').value=path;$('browse-list').replaceChildren(el('div','empty','Загрузка…'));$('browse-select').disabled=true;$('mkdir-submit').disabled=true;try{const d=await api('dirs?path='+encodeURIComponent(path));browsePath=d.path;$('browse-path').value=d.path;const list=$('browse-list');list.replaceChildren();if(!d.dirs.length)list.append(el('div','empty','Нет подкаталогов.'));for(const n of d.dirs){list.append(btn('📁 '+n,()=>loadDirs(d.path+(d.path.endsWith(':')||d.path.endsWith('/')?'':'/')+n),'secondary'))}if(d.truncated)list.append(el('div','empty','Показаны первые 2000 каталогов.'));$('browse-select').disabled=false;$('mkdir-submit').disabled=false}catch(e){$('browse-list').replaceChildren(diagnostic(el('div','empty notice error'),e.message));throw e}}
$('drive-open').onclick=()=>safe(()=>openSetup());
$('local-open').onclick=()=>safe(()=>browse(null,state.roots[0]));
$('import-open').onclick=()=>{$('import-form').reset();$('import-dialog').showModal()};
$('job-new').onclick=()=>openJob();
$('job-form').elements.mode.onchange=modeHint;
$('log-close').onclick=()=>{logId=null;$('log-panel').hidden=true};
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
document.querySelectorAll('.browse').forEach(b=>b.onclick=()=>safe(()=>browse(b.dataset.field,$('job-form').elements[b.dataset.field].value)));
$('browse-root').onchange=()=>safe(()=>loadDirs($('browse-root').value));
$('browse-go').onclick=()=>safe(()=>loadDirs($('browse-path').value));
$('browse-up').onclick=()=>safe(()=>{let base=$('browse-root').value;if(!browsePath)return loadDirs(base);if(browsePath===base)return;let p=browsePath.lastIndexOf('/');let parent=p<0?base:browsePath.slice(0,p);if(!parent.startsWith(base))parent=base;return loadDirs(parent)});
$('browse-select').onclick=()=>{if(browseField)$('job-form').elements[browseField].value=browsePath;$('browse-dialog').close()};

$('config-file').onchange=()=>safe(async()=>{const f=$('config-file').files[0];if(f){if(f.size>900000)throw Error('Файл слишком большой');$('import-form').elements.config.value=await f.text()}});
for(const [id,path,msg] of [['import-form','import','Конфигурация импортирована.'],['job-form','job','Задание сохранено.']]){$(id).onsubmit=e=>{e.preventDefault();const f=e.currentTarget,submit=f.querySelector('[type=submit]');safe(async()=>{submit.disabled=true;try{await post(path,Object.fromEntries(new FormData(f)),msg);f.reset();f.closest('dialog').close()}catch(e){alert(e.message)}finally{submit.disabled=false}})}}
// The configuration wizard uses only the app API, never a desktop executable.
async function openSetup(remote=null){
 editingRemote=remote;setupKey='';
 if(setupBusy()){$('drive-form').hidden=true;$('setup-stage').hidden=false;$('setup-title').textContent='Подключение: '+state.setup.name;$('drive-dialog').showModal();renderSetup(state.setup);return;}
 const form=$('drive-form');form.reset();form.hidden=false;$('setup-stage').hidden=true;
 $('setup-title').textContent=remote?'Настройки: '+remote.name:'Подключить хранилище';
 if(!providers.length)providers=await api('providers');
 const priority=['drive','onedrive','dropbox','s3','webdav','sftp','ftp','b2','mega','pcloud','box'];
 const pretty={drive:'Google Drive',onedrive:'Microsoft OneDrive',dropbox:'Dropbox',s3:'S3 / совместимые хранилища',webdav:'WebDAV',sftp:'SFTP',ftp:'FTP',b2:'Backblaze B2',mega:'MEGA',pcloud:'pCloud',box:'Box'};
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
