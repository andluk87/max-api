'use strict';
(()=>{
 let env;
 const $=x=>document.getElementById(x);
 let pendingUser=null,linkScope=0,listVersion=0;
 function hideLink(){
  $('chat-link-url').value='';
  $('chat-link-owner').textContent='';
  $('chat-link-result').hidden=true;delete $('chat-link-result').dataset.linkId;
  $('chat-link-create').querySelector('button').disabled=false;
  linkStatus('');
 }
 function linkStatus(message,error=false){
  $('chat-link-status').textContent=message;
  $('chat-link-status').classList.toggle('error',error);
 }
 async function listLinks(){
  const version=++listVersion;
  try{
   const data=await (await env.api('admin/chat-links')).json();
   if(version!==listVersion)return;
   const list=$('chat-link-list');
   list.replaceChildren();
   if(!data.links.length)list.textContent='Активных ссылок пока нет.';
   for(const link of data.links){
    const row=document.createElement('div'),info=document.createElement('div');
    const title=document.createElement('strong'),dates=document.createElement('small');
    title.textContent=link.name;
    const time=seconds=>new Date(seconds*1000).toLocaleString('ru-RU');
    dates.textContent='Создана '+time(link.created)+' · '+(link.last_seen?'Последний вход '+time(link.last_seen):'Входов пока не было');
    info.append(title,dates);
    const revoke=env.uiButton('Отозвать',async()=>{
     if(!confirm('Отозвать ссылку «'+link.name+'»? Она перестанет открывать чат.'))return;
     const scope=linkScope;
     try{
      await env.api('admin/chat-links/'+encodeURIComponent(link.id),'DELETE');
      if(scope!==linkScope)return;
      if($('chat-link-result').dataset.linkId===String(link.id))hideLink();
      linkStatus('Ссылка «'+link.name+'» отозвана.');
      await listLinks();
     }catch(e){if(scope===linkScope)linkStatus(e.message,true);}
    },'danger');
    row.append(info,revoke);list.append(row);
   }
  }catch(e){if(version===listVersion)linkStatus('Не удалось загрузить список ссылок. '+e.message,true);}
 }
 async function createLink(event){
  event.preventDefault();
  const field=$('chat-link-name'),name=field.value.trim(),button=event.currentTarget.querySelector('button');
  if(button.disabled)return;
  if(!name){linkStatus('Введите название ссылки.',true);field.focus();return;}
  const scope=linkScope;
  button.disabled=true;linkStatus('Создаём ссылку…');
  try{
   const {id,name:owner,token}=await (await env.api('admin/chat-links','POST',{name})).json();
   if(scope!==linkScope)return;
   if(!token)throw Error('Сервер не вернул ссылку.');
   const result=$('chat-link-result'),url=$('chat-link-url');
   result.dataset.linkId=String(id);
   $('chat-link-owner').textContent='Ссылка «'+owner+'» показывается только один раз. Скопируйте её перед закрытием.';
   url.value=new URL('/chat#'+token,location.origin).href;
   field.value='';result.hidden=false;linkStatus('');
   url.focus();url.select();
   await listLinks();
  }catch(e){if(scope===linkScope){linkStatus(e.message,true);button.disabled=false;}}
 }
 async function copyLink(){
  const field=$('chat-link-url'),scope=linkScope;
  if(!field.value)return;
  field.focus();field.select();
  let copied=false;
  try{await navigator.clipboard.writeText(field.value);copied=true;}
  catch{try{copied=document.execCommand('copy');}catch{}}
  if(scope===linkScope && field.value)linkStatus(copied?'Ссылка скопирована.':'Ссылка выделена. Нажмите Ctrl+C или выберите «Копировать».');
 }
 function hideKey(){
  linkScope++;listVersion++;
  hideLink();$('chat-link-name').value='';
  $('chat-link-list').replaceChildren();
  closeKeyDialog();
 }
 function closeKeyDialog(){
  const dialog=$('newkeybox');
  pendingUser=null;
  $('newuserkey').value='';
  $('keystatus').textContent='';
  if(dialog.open){
   if(dialog.close)dialog.close();else dialog.removeAttribute('open');
  }
 }
 function keyDialog(user,key='',created=false){
  const dialog=$('newkeybox'),field=$('newuserkey');
  if(!key && dialog.open)return;
  if(!key && $('admincreate').querySelector('button').disabled){
   env.notice('Дождитесь создания пользователя.');return;
  }
  pendingUser=key?null:user;
  const title=key?(created?'Ключ создан для':'Ключ заменён для'):'Заменить ключ для';
  $('keytitle').textContent=title+' «'+user.name+'»'+(key?'':'?');
  $('keyinfo').textContent=key
    ?(created?'':'Прежний ключ отозван. ')+'Скопируйте новый ключ и передайте его пользователю. После закрытия окна показать его снова нельзя.'
    :'Прежний ключ сразу перестанет работать. Для входа в панель и запросов API понадобится новый ключ.';
  $('keyblocked').hidden=!!user.enabled;
  $('keystatus').textContent='';
  $('keystatus').className='';
  field.value=key;field.hidden=!key;
  $('copyuserkey').hidden=!key;
  $('rotateuserkey').hidden=!!key;
  $('hideuserkey').textContent=key?'Я сохранил ключ':'Отмена';
  if(!dialog.open){
   if(dialog.showModal)dialog.showModal();else dialog.setAttribute('open','');
  }
  if(key){field.focus();field.select();}else $('hideuserkey').focus();
 }
 async function replaceKey(){
  const user=pendingUser,button=$('rotateuserkey');
  if(!user||button.disabled)return;
  button.disabled=true;$('hideuserkey').disabled=true;
  $('keystatus').className='';
  $('keystatus').textContent='Запрашиваем новый ключ…';
  try{
   const data=await (await env.api('admin/users/'+user.id+'/key','POST')).json();
   if(user!==pendingUser)return;
   if(!data.api_key)throw Error('Сервер не вернул ключ.');
   keyDialog(data.user || user,data.api_key);
   load().catch(e=>env.notice(e.message));
  }catch(e){
   $('keystatus').className='error';
   $('keystatus').textContent='Не удалось получить новый ключ. '+e.message;
  }finally{button.disabled=false;$('hideuserkey').disabled=false;}
 }
 async function copyKey(){
  const field=$('newuserkey');
  if(!field.value)return;
  field.focus();field.select();
  let copied=false;
  try{await navigator.clipboard.writeText(field.value);copied=true;}
  catch{try{copied=document.execCommand('copy');}catch{}}
  $('keystatus').textContent=copied?'Ключ скопирован.':'Ключ выделен. Выберите «Копировать» или нажмите Ctrl+C.';
 }
 const statsLabels={messages_received:'Получено сообщений',saved_messages:'Сохранённых сообщений',favorites:'Избранных чатов',schedules_enabled:'Включённых расписаний',relay_rules:'Правил пересылки',relays_enabled:'Включённых пересылок',api_requests:'Запросов API',api_errors:'Ошибок API',disk_bytes:'Объём данных, байт',direct_sent:'Прямых отправок API',direct_unknown:'Прямых отправок с неизвестным результатом'};
 const states={skipped_repost:'Перепост пропущен',skipped_duplicate:'Дубль пропущен',pending:'Ожидает',sending:'Отправляется',sent:'Отправлено',unknown:'Неизвестный результат',failed:'Ошибка',cancelled:'Отменено'};
 async function load(){
  listLinks();
  const data=await (await env.api('admin/users')).json();$('adminusers').replaceChildren();
  $('admintotals').textContent='Пользователей: '+(data.users.length-1)+' · Активных: '+data.users.filter(u=>u.id!=='admin'&&u.enabled).length+' · Время работы: '+Math.floor(data.uptime_seconds/60)+' мин.';
  const total=document.createElement('p');total.textContent='Всего: сообщений '+data.totals.messages_received+' · Сохранённых '+data.totals.saved_messages+' · Расписаний '+data.totals.schedules_enabled+' · Включённых пересылок '+data.totals.relays_enabled+' · Запросов API '+data.totals.api_requests+' · Ошибок '+data.totals.api_errors+' · Данных '+data.totals.disk_bytes+' байт';$('adminusers').append(total);
  const daily=document.createElement('details'),label=document.createElement('summary');label.textContent='Запросы и ошибки по дням (UTC)';daily.append(label);data.daily.forEach(day=>{const p=document.createElement('p');p.textContent=day.day+' · Запросов '+day.requests+' · Ошибок '+day.errors;daily.append(p);});$('adminusers').append(daily);
  data.users.forEach(user=>{
   const card=document.createElement('article');card.className='incomingcard';const heading=document.createElement('h3');heading.textContent=user.name+' · '+(user.enabled?'Доступ разрешён':'Заблокирован');
   const info=document.createElement('p');info.textContent='MAX: '+(env.labels?.[user.max_state]||user.max_state)+' · Последний запрос: '+(user.last_seen?new Date(user.last_seen*1000).toLocaleString():'—');card.append(heading,info);
   const list=document.createElement('dl');list.className='adminstats';Object.entries(statsLabels).forEach(([key,label])=>{const term=document.createElement('dt'),value=document.createElement('dd');term.textContent=label;value.textContent=user.stats[key] || 0;list.append(term,value);});card.append(list);
   for(const [key,label] of [['campaign_deliveries','Отправки сохранённых сообщений'],['relay_deliveries','Автопересылки']]){const p=document.createElement('p');p.textContent=label+': '+(Object.entries(user.stats[key] || {}).map(([state,count])=>(states[state] || state)+' '+count).join(' · ') || 'нет');card.append(p);}
   const modules=document.createElement('div');modules.className='news-module-access';const moduleLabel=document.createElement('label');moduleLabel.className='checkline';const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=user.modules?.news===true;moduleLabel.append(toggle,document.createTextNode('Модуль «ИИ-парсер новостей»'));modules.append(moduleLabel);const hint=document.createElement('small');hint.textContent=toggle.checked?'Доступ разрешён: свои новости, настройки и аккаунт MAX':'Выключен: вкладка скрыта, автоматическая обработка остановлена';modules.append(hint);toggle.onchange=async()=>{toggle.disabled=true;try{await env.api('admin/users/'+user.id+'/modules/news','PATCH',{enabled:toggle.checked});env.notice('Доступ к ИИ-парсеру '+(toggle.checked?'включён':'выключен')+' для '+user.name);await load();}catch(e){toggle.checked=!toggle.checked;env.notice(e.message);}finally{toggle.disabled=false;}};card.append(modules);
   const chatAccess=document.createElement('div');chatAccess.className='ai-chat-module-access';
   const chatLabel=document.createElement('label');chatLabel.className='checkline';
   const chatToggle=document.createElement('input');chatToggle.type='checkbox';chatToggle.checked=user.modules?.ai_chat===true;chatToggle.disabled=user.id==='admin';
   chatLabel.append(chatToggle,document.createTextNode('Модуль «Чат с ИИ»'));
   const chatHint=document.createElement('small');chatHint.textContent='Личный чат с локальной моделью Ollama. Работает независимо от парсера новостей.';
   chatAccess.append(chatLabel,chatHint);card.append(chatAccess);
   chatToggle.onchange=async()=>{
    chatToggle.disabled=true;
    try{
     await env.api('admin/users/'+user.id+'/modules/ai-chat','PATCH',{enabled:chatToggle.checked});
     env.notice('Чат с ИИ '+(chatToggle.checked?'включён':'выключен')+' для '+user.name);
    }catch(error){chatToggle.checked=!chatToggle.checked;env.notice(error.message);return;}
    finally{chatToggle.disabled=false;}
    load().catch(e=>env.notice(e.message));
   };
   card.append(env.uiButton('Открыть панель' ,()=>env.manageAccount(user.id,user.name)));
   if(user.id!=='admin')card.append(env.uiButton('Переименовать',async()=>{const name=prompt('Имя пользователя',user.name);if(!name?.trim())return;await env.api('admin/users/'+user.id,'PATCH',{name:name.trim()});await load();}),env.uiButton('Заменить ключ',()=>keyDialog(user)),env.uiButton(user.enabled?'Заблокировать':'Разблокировать',async()=>{await env.api('admin/users/'+user.id+'/enabled','PATCH',{enabled:!user.enabled});await load();env.notice('Доступ пользователя изменён');}),env.uiButton('Удалить пользователя',async()=>{if(!confirm('Удалить пользователя «'+user.name+'» и отозвать ключ? Фоновые задачи будут остановлены, данные останутся в отдельной папке на сервере.'))return;await env.api('admin/users/'+user.id,'DELETE');await load();},'danger'));
   $('adminusers').append(card);
  });
  const actions={create:'Создание пользователя',rename:'Изменение имени',rotate_key:'Замена ключа',enable:'Разблокировка',disable:'Блокировка',delete:'Удаление',news_enable:'Включение модуля ИИ-парсера',news_disable:'Выключение модуля ИИ-парсера',chat_enable:'Включение чата с ИИ',chat_disable:'Выключение чата с ИИ'};
  $('adminaudit').replaceChildren();data.audit.forEach(row=>{const p=document.createElement('p');p.textContent=new Date(row.created*1000).toLocaleString()+' · '+(actions[row.action] || row.action)+' · '+(data.users.find(u=>u.id===row.uid)?.name || 'Удалённый пользователь');$('adminaudit').append(p);});
 }
 function init(args){
 env=args;
 $('chat-link-create').onsubmit=createLink;
 $('chat-link-hide').onclick=hideLink;
 $('chat-link-copy').onclick=copyLink;
 $('hideuserkey').onclick=closeKeyDialog;
 $('rotateuserkey').onclick=replaceKey;
 $('copyuserkey').onclick=copyKey;
 $('newkeybox').oncancel=e=>{e.preventDefault();if(!$('rotateuserkey').disabled)closeKeyDialog();};
 window.addEventListener('pagehide',hideKey);
 $('adminrefresh').onclick=()=>load().catch(e=>env.notice(e.message));
 $('admincreate').onsubmit=async e=>{e.preventDefault();const button=e.currentTarget.querySelector('button');button.disabled=true;try{const data=await (await env.api('admin/users','POST',{name:$('adminname').value.trim()})).json();$('adminname').value='';keyDialog(data.user,data.api_key,true);await load();}catch(err){env.notice(err.message);}finally{button.disabled=false;}};
 }
 globalThis.AdminUI={init,load,hideKey};
})();
