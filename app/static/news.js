'use strict';
window.NewsUI=(()=>{
 let env,state,selected=null,dirty=false,view='feed',archiveItems=[],queuePreviewTarget=null;
 const edits=new Map(),$=id=>document.getElementById(id);
 const labels={new:'Новая',draft:'На проверке',queued:'В очереди',published:'Опубликована',error:'Ошибка',rejected:'Отклонена'};
 const fields={provider:'Сервис ИИ',yandex_folder_id:'Folder ID каталога Yandex Cloud',yandex_model:'Модель Яндекс',enabled:'Модуль включён',paused:'Приостановить отправку',source:'Страница новостей',interval:'Проверять каждые',automatic:'Режим публикации',length:'Длина пересказа, символов',rewrite_title:'Создавать новый заголовок',photos_allowed:'Разрешаю использовать фотографии источника',ollama:'Адрес Ollama',model:'Модель',ollama_threads:'Потоки CPU (0 — авто)',ollama_warm:'Держать модель в памяти 30 минут',ollama_fast:'Быстрый пересказ',hourly:'Отправок в час',daily:'Отправок в сутки',start_hour:'Публикация с часа',end_hour:'Публикация до часа',timezone:'Часовой пояс',excluded:'Исключить темы (через запятую)'};
 const groups=[['Основное',['enabled','paused','source','interval','automatic'],false],['Текст и фотографии',['length','rewrite_title','photos_allowed'],false],['Искусственный интеллект',['provider','ollama','model','ollama_threads','ollama_warm','ollama_fast','yandex_folder_id','yandex_model'],false],['Лимиты, расписание и исключения',['hourly','daily','start_hour','end_hour','timezone','excluded'],true]];
 const defaults={provider:'ollama',ollama_threads:0,ollama_warm:false,ollama_fast:false,yandex_folder_id:'',yandex_model:'aliceai-llm'};
 function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
 function feedback(text,error=false){const box=$('news-feedback');box.textContent=text;box.hidden=!text;box.classList.toggle('news-error',error);}
 function action(label,fn,primary=false){const b=node('button',label,primary?'':'secondary');b.type='button';b.onclick=async()=>{b.disabled=true;b.setAttribute('aria-busy','true');const original=b.textContent;b.textContent='Подождите…';try{await fn();}catch(e){feedback(e.message,true);}finally{b.disabled=false;b.removeAttribute('aria-busy');b.textContent=original;}};return b;}
 async function request(path,method='POST',body){return env.api('news'+path,method,body);}
 function empty(title,text){const box=node('div',undefined,'news-empty');box.append(node('h3',title),node('p',text));return box;}
 function badge(status){return node('span',labels[status]||status,'news-badge news-status-'+status);}
 function showView(name){view=name;for(const v of ['feed','queue','archive','destinations','settings','history'])$('news-view-'+v).hidden=v!==name;document.querySelectorAll('[data-news-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.newsView===name)));}
 function formValues(){
  const settings={};
  for(const key of Object.keys(fields)){
   const i=$('news-field-'+key);
   settings[key]=i.type==='checkbox'?i.checked:key==='automatic'?i.value==='true':i.type==='number'||key==='interval'?Number(i.value):key==='excluded'?i.value.split(',').map(v=>v.trim()).filter(Boolean):i.value;
  }
  return settings;
 }
 function markDirty(changed){
  dirty=changed;
  $('news-unsaved').textContent=changed?'Есть несохранённые изменения':'Настройки сохранены';
 }
 function connectionNotice(result,text,error=false){
  result.textContent=text;
  result.classList.toggle('news-error',error);
  result.hidden=!text;
  if(text&&result.isConnected)result.scrollIntoView({block:'nearest',behavior:'instant'});
 }
 function setupCloud(box){
  const cloud=node('div',undefined,'news-cloud-settings');
  cloud.dataset.newsProvider='yandex';
  const folder=$('news-field-yandex_folder_id'),model=$('news-field-yandex_model');
  const provider=$('news-field-provider'),submit=$('news-settings').querySelector('[type=submit]');
  folder.placeholder='ID или ссылка на каталог в консоли';
  for(const input of [folder,model]){input.autocomplete='off';input.spellcheck=false;input.autocapitalize='none';}
  const models=node('datalist');models.id='news-yandex-models';
  for(const name of ['yandexgpt/latest','aliceai-llm','yandexgpt-5.1','yandexgpt-5-pro']){
   const option=node('option');option.value=name;models.append(option);
  }
  model.setAttribute('list',models.id);
  const guide=node('details'),steps=node('ol');
  function link(text,url){
   const a=node('a',text);a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a;
  }
  function step(...content){const item=node('li');item.append(...content);steps.append(item);}
  step('В ',link('консоли Яндекса','https://console.yandex.cloud/'),' откройте каталог с активным ',link('платёжным аккаунтом','https://center.yandex.cloud/billing/accounts'),'. Скопируйте Folder ID под именем каталога.');
  step('В этом каталоге создайте ',link('сервисный аккаунт','https://console.yandex.cloud/link/iam'),' с ролью ',node('code','ai.languageModels.user'),'.');
  step('Откройте аккаунт и выберите «Создать новый ключ» → ',link('«Создать API-ключ»','https://yandex.cloud/ru/docs/iam/operations/authentication/manage-api-keys#create-api-key'),'. Для области действия выберите ',node('code','yc.ai.languageModels.execute'),'. Сразу скопируйте секретное значение. ID ключа для входа не подходит.');
  guide.append(node('summary','Где взять Folder ID и API-ключ?'),steps);
  const label=node('label','API-ключ сервисного аккаунта'),secret=node('input');
  secret.type='password';secret.id='news-yandex-secret';secret.autocomplete='new-password';secret.maxLength=1024;
  label.append(secret);
  const keyStatus=node('small'),result=node('div',undefined,'news-feedback');
  result.id='news-yandex-result';result.setAttribute('role','status');result.hidden=true;
  const actions=node('div',undefined,'row');
  const connect=action('Проверить и подключить',()=>connectAI(true),true);
  connect.id='news-yandex-connect';
  const save=action('Сохранить без проверки',()=>connectAI(false));
  const remove=action('Удалить ключ',async()=>{
   if(!confirm('Удалить сохранённый ключ Яндекса? Облачный пересказ без него остановится.'))return;
   await withLock(async()=>{
    await request('/yandex-key','DELETE');
    if(!cloud.isConnected)return;
    secret.value='';state.yandex_key_configured=false;
    keyInfo();syncDirty();connectionNotice(result,'Ключ удалён.');
   });
  });
  function keyInfo(){
   remove.hidden=!state.yandex_key_configured;
   secret.placeholder=state.yandex_key_configured?'Оставьте пустым, чтобы использовать сохранённый ключ':'Секретное значение ключа';
   keyStatus.textContent=state.yandex_key_configured?'Ключ сохранён. Для замены вставьте новый.':'Вставляйте ключ через HTTPS или SSH-туннель.';
  }
  function syncDirty(){
   const current=formValues();
   markDirty(!!secret.value||Object.keys(fields).some(k=>JSON.stringify(current[k])!==JSON.stringify(state.settings[k]??defaults[k])));
  }
  async function withLock(fn){
   const controls=[provider,folder,model,secret,connect,save,remove,submit,$('news-yandex-setup')];
   if(submit.disabled)return;
   controls.forEach(i=>i.disabled=true);
   try{await fn();}
   catch(e){if(cloud.isConnected)connectionNotice(result,e.message,true);}
   finally{if(cloud.isConnected)controls.forEach(i=>i.disabled=false);}
  }
  async function connectAI(check){
   if(!folder.value.trim()&&!model.value.trim().startsWith('gpt://')){folder.focus();return connectionNotice(result,'Укажите Folder ID или ссылку на каталог Яндекса.',true);}
   if(!secret.value.trim()&&!state.yandex_key_configured){secret.focus();return connectionNotice(result,'Вставьте секретное значение API-ключа.',true);}
   if(!check&&!confirm('Сохранить и использовать Яндекс без проверки? Новые пересказы будут платными.'))return;
   const body={folder_id:folder.value.trim(),model:model.value.trim()};
   if(secret.value.trim())body.key=secret.value.trim();
   if(!check)body.check=false;
   await withLock(async()=>{
    connectionNotice(result,check?'Проверяем доступ к модели…':'Сохраняем подключение…');
    const data=await(await request('/yandex-connect','POST',body)).json();
    if(!cloud.isConnected)return;
    folder.value=data.folder_id||body.folder_id;model.value=data.models[0];
    secret.value='';state.yandex_key_configured=true;
    Object.assign(state.settings,{provider:'yandex',yandex_folder_id:folder.value,yandex_model:model.value});
    keyInfo();syncDirty();
    const next=dirty?' Сохраните остальные изменения отдельно.':state.settings.enabled?' Для пробы нажмите «Загрузить последнюю в черновик».':' Для пересказа включите модуль и сохраните настройки.';
    connectionNotice(result,data.message+next);
   });
  }
  for(const field of [secret,provider,folder,model])field.addEventListener('input',()=>{
   markDirty(true);connectionNotice(result,'');
  });
  keyInfo();
  actions.append(connect,save,remove);
  cloud.append(models,guide,label,keyStatus,node('p','Проверка — один платный запрос без статьи. После подключения Яндекс будет получать тексты для пересказа и брать плату по тарифу. Режим публикации сохранится.','news-hint'),actions,result);
  box.append(cloud);
 }
 function openYandex(){
  const provider=$('news-field-provider');
  if(!provider||provider.disabled)return;
  showView('settings');
  if(provider.value!=='yandex'){
   provider.value='yandex';
   if(!state.yandex_key_configured&&!$('news-field-yandex_folder_id').value)$('news-field-yandex_model').value='yandexgpt/latest';
   provider.dispatchEvent(new Event('input'));
   updateAIFields();
  }
  provider.closest('.news-setting-group').scrollIntoView({block:'start',behavior:'instant'});
  $('news-field-yandex_folder_id').focus({preventScroll:true});
 }
 function makeSettings(){
  if(dirty||$('news-yandex-connect')?.disabled)return;
  $('news-fields').replaceChildren();
  for(const [title,keys,fold] of groups){const box=node(fold?'details':'div',undefined,'news-setting-group');box.append(node(fold?'summary':'h3',title));const grid=node('div',undefined,'news-setting-grid');
   for(const key of keys){const val=state.settings[key]??defaults[key]??'',label=node('label',fields[key]);let input;
    if(key==='interval'||key==='automatic'||key==='provider'){input=node('select');const options=key==='provider'?[['ollama','Локально — Ollama'],['yandex','Облако — Алиса AI / YandexGPT']]:key==='interval'?[[15,'15 минут']]:[['false','Сначала проверять вручную'],['true','Публиковать автоматически']];options.forEach(([value,text])=>{const option=node('option',text);option.value=value;input.append(option);});input.value=String(val);}
    else{input=node('input');input.type=typeof val==='boolean'?'checkbox':typeof val==='number'?'number':key==='source'||key==='ollama'?'url':'text';if(input.type==='checkbox'){input.checked=val;label.className='checkline news-switch';}else input.value=Array.isArray(val)?val.join(', '):val;}
    if(key==='ollama_threads'){input.min='0';input.max='256';input.step='1';}
    if(key==='ollama_fast')input.setAttribute('aria-describedby','news-ollama-fast-hint');
    if(['ollama','model','ollama_threads','ollama_warm','ollama_fast'].includes(key))label.dataset.newsProvider='ollama';if(['yandex_folder_id','yandex_model'].includes(key))label.dataset.newsProvider='yandex';if(key==='provider')input.onchange=updateAIFields;input.id='news-field-'+key;input.oninput=()=>markDirty(true);if(input.type==='checkbox')label.prepend(input);else label.append(input);grid.append(label);
   }box.append(grid);if(keys.includes('provider')){
    const hint=node('p','Быстрый режим сокращает пересказ до 2–3 предложений и использует отрывки длинных статей. Он также удерживает модель в памяти до 30 минут.','news-hint');
    hint.id='news-ollama-fast-hint';hint.dataset.newsProvider='ollama';box.append(hint);
    const check=action('Проверить ИИ',async()=>{if(dirty)throw Error('Сначала сохраните настройки');feedback('Проверяем выбранный сервис ИИ…');const r=await(await request('/ai')).json();feedback(r.message||'Доступные модели: '+(r.models.join(', ')||'модели не загружены'));});
    check.dataset.newsProvider='ollama';box.append(check);
   }$('news-fields').append(box);
   if(keys.includes('provider'))setupCloud(box);
  }
  updateAIFields();
  $('news-yandex-setup').disabled=false;
 }
 function updateAIFields(){const provider=$('news-field-provider')?.value||'ollama';document.querySelectorAll('[data-news-provider]').forEach(el=>el.hidden=el.dataset.newsProvider!==provider);}
 function renderPublicationStatus(){const box=$('news-publication-status');box.replaceChildren();const info=state.publication;box.hidden=!info;if(!info)return;box.append(node('strong',info.automatic?'Автопубликация включена':'Автопубликация выключена'));if(info.reasons.length){const list=node('ul');for(const reason of info.reasons)list.append(node('li',reason));box.append(list);}else box.append(node('p','Готовые новости автоматически поступают в очередь. Интервал в каждом чате — не менее 15 минут.'));if(info.manual_drafts)box.append(node('small','Черновиков с ручным подтверждением: '+info.manual_drafts+'. Их отправка требует подтверждения или отдельного разрешения.'));if(info.scan_error)box.append(node('p','Проверка источника: '+info.scan_error.message+'. Ошибка источника не блокирует уже подготовленную очередь.','news-inline-error'));}
 function renderStats(){const scan=state.scan;$('news-scan-status').textContent=!scan?'Источник ещё не проверен. Включите модуль и нажмите «Проверить новости».':(scan.baseline?'Первый запуск: '+scan.found+' статей отмечено как архив, без публикации. Новые статьи появятся после следующей проверки.':'Последняя проверка: найдено новых статей — '+scan.found)+ ' · '+new Date(scan.time*1000).toLocaleString();$('news-import-latest').disabled=!state.settings.enabled;const enabled=state.settings.enabled,paused=state.settings.paused;$('news-state').textContent=!enabled?'Выключен':paused?'Отправка на паузе':'Работает';$('news-check').disabled=!enabled;$('news-stats').replaceChildren();for(const [label,count] of [['На проверке',state.articles.filter(a=>a.status==='draft').length],['В очереди',(state.queue||state.deliveries).filter(d=>d.status==='queued').length],['Опубликовано',state.articles.filter(a=>a.status==='published').length],['Ошибок',state.articles.filter(a=>a.status==='error').length],['Получателей',state.destinations.filter(d=>d.enabled).length]]){const box=node('div',undefined,'news-stat');box.append(node('strong',String(count)),node('span',label));$('news-stats').append(box);}}
 function renderDestinations(){const query=$('news-destination-search').value.toLocaleLowerCase();$('news-destinations').replaceChildren();const list=state.destinations.filter(d=>(d.name+' '+d.chat_id).toLocaleLowerCase().includes(query));if(!list.length){$('news-destinations').append(empty('Получателей пока нет','Загрузите каналы и группы или измените поисковый запрос.'));return;}
  for(const d of list){const card=node('div',undefined,'news-destination');const name=node('div');name.append(node('strong',d.name),node('small','ID: '+d.chat_id));card.append(name);const controls=node('div',undefined,'row');for(const [key,label] of [['enabled','Публиковать'],['photos','С фото']]){const wrap=node('label',label,'checkline'),i=node('input');i.type='checkbox';i.checked=!!d[key];i.onchange=async()=>{i.disabled=true;try{await request('/destination','PUT',{chat_id:d.chat_id,enabled:!!d.enabled,photos:!!d.photos,[key]:i.checked});d[key]=i.checked;renderStats();feedback('Получатель сохранён');}catch(e){i.checked=!!d[key];feedback(e.message,true);}finally{i.disabled=false;}};wrap.prepend(i);controls.append(wrap);}controls.append(action('Отправить тест',async()=>{await request('/destination/'+d.chat_id+'/test');feedback('Тест отправлен: '+d.name);}));card.append(controls);$('news-destinations').append(card);}
 }
 function renderArticles(){const query=$('news-search').value.toLocaleLowerCase(),filter=$('news-filter').value;const list=state.articles.filter(a=>(filter==='all'||a.status===filter)&&((a.data.title||'')+' '+(a.data.ai_title||'')).toLocaleLowerCase().includes(query));$('news-articles').replaceChildren();if(!list.length){$('news-articles').append(empty('Здесь пока нет новостей','Выберите другой статус или запустите проверку источника.'));selected=null;}else if(!list.some(a=>a.id===selected))selected=list[0].id;
  for(const a of list){const b=node('button',undefined,'news-list-item');b.type='button';b.setAttribute('aria-pressed',String(a.id===selected));b.append(badge(a.status),node('strong',a.data.ai_title||a.data.title||'Новость #'+a.id),node('small',new Date(a.created*1000).toLocaleString()));b.onclick=()=>{selected=a.id;queuePreviewTarget=null;renderArticles();};$('news-articles').append(b);}renderDetail();
 }
 function renderDetail(){if(queuePreviewTarget&&queuePreviewTarget.article_id!==selected)queuePreviewTarget=null;const root=$('news-detail');root.replaceChildren();const a=state.articles.find(x=>x.id===selected);if(!a){root.append(empty('Выберите новость','Здесь появятся текст, фотография и настройки отправки.'));return;}
  const data=a.data,editable=['draft','published'].includes(a.status),cached=edits.get(a.id)||{title:data.ai_title||data.title||'',summary:data.summary||''};root.append(badge(a.status),node('h3','Новость #'+a.id));if(a.publication_note)root.append(node('p',a.publication_note,'news-hint'));else if(data.manual_only)root.append(node('p','Ручной черновик: автоматическая публикация отключена для этой копии.','news-hint'));if(a.error)root.append(node('p',a.error,'news-inline-error'));
  const layout=node('div',undefined,'news-detail-grid'),form=node('div'),preview=node('div',undefined,'news-preview');const title=node('input'),summary=node('textarea');title.value=cached.title;summary.value=cached.summary;title.disabled=!editable;summary.disabled=!editable;summary.rows=9;const titleLabel=node('label','Заголовок'),summaryLabel=node('label','Краткий пересказ');titleLabel.append(title);summaryLabel.append(summary);const count=node('small');form.append(titleLabel,summaryLabel,count);
  preview.append(node('small',queuePreviewTarget?'ПРЕДПРОСМОТР ДЛЯ '+queuePreviewTarget.name:'ПРЕДПРОСМОТР ПОСТА'));let photoCredit=null;if(data.image&&state.settings.photos_allowed&&(!queuePreviewTarget||queuePreviewTarget.photos)){const image=node('img');image.src=data.image;image.alt='Фотография новости';image.loading='lazy';photoCredit=data.photo_author?node('div','📸 Фото: '+data.photo_author,'news-photo-credit'):null;image.onerror=()=>{image.hidden=true;if(photoCredit)photoCredit.hidden=true;};preview.append(image);}const heading=node('strong'),text=node('div',undefined,'news-preview-text');preview.append(heading,text);if(photoCredit)preview.append(photoCredit);const source=node('div',undefined,'news-preview-source');source.append(document.createTextNode('Подробности на сайте: '));const link=node('a',data.source||'МК на Чукотке');link.href=a.url;link.target='_blank';link.rel='noopener';source.append(link);preview.append(source);const links=state.post_links||{max:'https://max.ru/channel_mkchukotka',telegram:'https://t.me/mkchukotka',vk:'https://vk.ru/mkchukotka',feedback:'https://max.ru/id540134012007_bot?start=9jBHQHHgwShBCw'};const socials=node('div',undefined,'news-preview-socials');socials.append(document.createTextNode('МК на Чукотке в '));[['MAX','max'],['ТГ','telegram'],['ВК','vk']].forEach(([label,key],i)=>{if(i)socials.append(document.createTextNode(' | '));const link=node('a',label);link.href=links[key];link.target='_blank';link.rel='noopener';socials.append(link);});preview.append(socials);if(data.hashtags?.length)preview.append(node('div',data.hashtags.join(' '),'news-preview-tags'));const feedbackLink=node('a','Обратная связь с редакцией','news-preview-feedback');feedbackLink.href=links.feedback;feedbackLink.target='_blank';feedbackLink.rel='noopener';preview.append(feedbackLink);
  function update(){heading.textContent=title.value;text.textContent=summary.value;count.textContent=summary.value.length+' символов'+(edits.has(a.id)?' · Правки не сохранены':'');}
  title.oninput=summary.oninput=()=>{edits.set(a.id,{title:title.value,summary:summary.value});update();};update();layout.append(form,preview);root.append(layout);const original=node('details');original.append(node('summary','Оригинальный заголовок'),node('p',data.title||a.url));root.append(original);
  const selectedTargets=[],targets=node('fieldset');targets.append(node('legend','Получатели'));for(const d of state.destinations.filter(d=>d.enabled)){const label=node('label',d.name,'checkline'),i=node('input');i.type='checkbox';const delivery=state.deliveries.find(item=>item.article_id===a.id&&item.chat_id===d.chat_id&&item.status!=='cancelled');i.checked=!delivery;i.disabled=!!delivery;if(delivery)label.append(node('small',delivery.status==='sent'?'Уже отправлено':delivery.status==='queued'?'В очереди — интервал 15 мин':'Отправка уже зарегистрирована — см. историю'));selectedTargets.push({i,id:d.chat_id});label.prepend(i);targets.append(label);}if(!selectedTargets.length)targets.append(node('p','Нет включённых получателей. Выберите их в разделе «Каналы и группы».'));root.append(targets);
  const actions=node('div',undefined,'row');async function save(){await request('/article/'+a.id,'PUT',{title:title.value,summary:summary.value});edits.delete(a.id);}
  if(editable)actions.append(action('Сохранить правки',async()=>{await save();feedback('Правки сохранены');await load();}));if(['draft','queued','published'].includes(a.status)){const publish=action('Опубликовать',async()=>{const ids=selectedTargets.filter(x=>x.i.checked).map(x=>x.id);if(!ids.length)throw Error('Выберите хотя бы одного получателя');if(editable)await save();await request('/article/'+a.id+'/publish','POST',ids);$('news-filter').value='all';selected=a.id;await load();const results=state.deliveries.filter(d=>d.article_id===a.id&&ids.includes(d.chat_id));const sent=results.filter(d=>d.status==='sent').length;const queued=results.filter(d=>d.status==='queued').length;const problem=results.find(d=>['failed','unknown'].includes(d.status))?.error;feedback('Отправлено: '+sent+'. В очереди: '+queued+'. Интервал между постами в каждом чате — 15 минут.'+(problem?' '+problem:''),sent+queued!==ids.length);},true);publish.disabled=!state.settings.enabled||state.settings.paused||!selectedTargets.some(x=>!x.i.disabled);actions.append(publish);}
  if(a.status==='draft'&&data.manual_only)actions.append(action('Разрешить автопубликацию',async()=>{if(!confirm('Разрешить автоматическую отправку этой ручной копии? Она может повторно публиковаться в выбранных каналах.'))return;await request('/article/'+a.id+'/allow-auto');await load();feedback(state.settings.automatic?'Автопубликация этой копии разрешена. Она будет проверена обработчиком в течение 30 секунд.':'Автопубликация этой копии разрешена. Включите автоматический режим в настройках.');}));actions.append(action('Обновить теги и фото',async()=>{await request('/article/'+a.id+'/refresh-tags');await load();feedback(a.status==='published'?'Теги, автор фото и превью обновлены. Отправленный пост в MAX не изменён.':'Теги и автор фото обновлены со страницы источника');}));if(a.status!=='queued')actions.append(action('Пересказать заново',async()=>{if(edits.has(a.id)&&!confirm('Заменить несохранённый текст новым пересказом?'))return;await request('/article/'+a.id+'/regenerate');edits.delete(a.id);await load();feedback(a.status==='published'?'Пересказ обновлён. Отправленные сообщения в MAX не изменены.':'Пересказ обновлён');}));if(!['published','queued'].includes(a.status))actions.append(action('Отклонить',async()=>{await request('/article/'+a.id+'/reject');edits.delete(a.id);await load();}));if(a.status==='queued')actions.append(action('Снять с очереди',async()=>{await request('/article/'+a.id+'/reject');await load();feedback('Ожидающие отправки отменены');}));root.append(actions);if(a.status==='published')root.append(node('p','Можно редактировать текст и пересказывать заново. Отправленные сообщения в MAX не изменяются, повторной автоматической отправки не будет. Для тестовой отправки выберите другой канал, куда эта статья ещё не публиковалась.','news-hint'));if(!state.settings.enabled||state.settings.paused)root.append(node('p','Отправка остановлена. Изменить режим можно в настройках.','news-hint'));
 }
 function renderQueue(){
  const items=state.queue||state.deliveries.filter(d=>['queued','sending'].includes(d.status));
  const pending=items.filter(d=>d.status==='queued').length;
  $('news-queue-count').textContent='Ожидают отправки: '+pending+' · Отправляются: '+items.filter(d=>d.status==='sending').length;
  $('news-queue-clear').disabled=!pending;const root=$('news-queue-items');root.replaceChildren();
  if(!items.length){root.append(empty('Очередь пуста','Готовые публикации появятся здесь после постановки на отправку.'));return;}
  for(const item of items){const card=node('article',undefined,'news-queue-item'),info=node('div');const a=state.articles.find(a=>a.id===item.article_id);const destination=state.destinations.find(d=>d.chat_id===item.chat_id);info.append(node('strong',item.title||a?.data.ai_title||'Новость #'+item.article_id),node('small',(item.recipient||destination?.name||item.chat_id)+' · '+(item.status==='sending'?'Отправляется':'В очереди')+' · '+new Date(item.created*1000).toLocaleString()));const controls=node('div',undefined,'row');controls.append(action('Посмотреть сообщение',async()=>{const a=await(await request('/article/'+item.article_id,'GET')).json();state.articles=state.articles.filter(old=>old.id!==a.id);state.articles.unshift(a);selected=a.id;$('news-filter').value='all';$('news-search').value='';state.deliveries=state.deliveries.filter(d=>d.article_id!==a.id).concat(a.deliveries||[]);queuePreviewTarget={article_id:a.id,name:item.recipient||destination?.name||item.chat_id,photos:destination?!!destination.photos:true};renderArticles();showView('feed');feedback('Открыт пост из очереди для '+queuePreviewTarget.name); }));if(item.status==='queued')controls.append(action('Убрать из очереди',async()=>{const result=await(await request('/queue/clear','POST',{article_id:item.article_id,chat_id:item.chat_id})).json();await load();feedback('Отменено отправок: '+result.cancelled);}));card.append(info,controls);root.append(card);}
 }
 let previewRequest=0;
 function closeSentPreview(){previewRequest++;$('news-sent-preview').close();$('news-sent-content').replaceChildren();}
 async function openSentPreview(d){
  const box=$('news-sent-preview'),content=$('news-sent-content'),ticket=++previewRequest;
  $('news-sent-title').textContent='Сообщение';$('news-sent-recipient').textContent=state.destinations.find(x=>x.chat_id===d.chat_id)?.name||d.chat_id;
  content.replaceChildren(node('p','Загружаем сообщение…','news-message-notice'));
  $('news-sent-close').onclick=closeSentPreview;
  box.oncancel=()=>{previewRequest++;};box.onclick=e=>{if(e.target===box){const r=box.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeSentPreview();}};
  if(!box.open)box.showModal();
  try{
   const r=await(await request('/sent/'+d.article_id+'/'+d.chat_id,'GET')).json();if(ticket!==previewRequest||!box.open)return;
   content.replaceChildren(node('p',r.notice,'news-message-notice'));
   if(r.message){const bubble=node('article',undefined,'news-message-bubble');bubble.append(RichMessage.photos(r.message.attaches||[]),RichMessage.render(r.message.text,r.message.elements||[]),node('small',new Date(d.created*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}),'news-message-time'));content.append(bubble);}else content.append(node('p','Сохранённый текст недоступен','news-message-notice'));
   await load();
  }catch(e){if(ticket===previewRequest&&box.open)content.replaceChildren(node('p',e.message,'news-message-notice news-error'));}
 }
 function renderHistory(){const status={queued:'В очереди · интервал 15 мин',cancelled:'Отменено',sent:'Отправлено',failed:'Отказ MAX',unknown:'Не подтверждено',sending:'Отправляется'};const table=node('table',undefined,'news-table'),head=node('tr');['Новость','Получатель','Результат','Время','Действия'].forEach(t=>head.append(node('th',t)));const thead=node('thead');thead.append(head);table.append(thead);const body=node('tbody');for(const d of state.deliveries){const row=node('tr'),result=node('td');result.append(node('strong',d.delete_state==='deleted'?'Удалено из MAX':d.delete_state==='deleting'?'Удаление выполняется':d.delete_state==='unknown'?'Удаление не подтверждено':status[d.status]||d.status));if(d.delete_error)result.append(node('small',d.delete_error));if(d.error)result.append(node('small',d.error));if(d.mid)result.append(node('small','ID сообщения: '+d.mid));row.append(node('td','#'+d.article_id),node('td',state.destinations.find(x=>x.chat_id===d.chat_id)?.name||d.chat_id),result,node('td',new Date(d.created*1000).toLocaleString()));const controls=node('td');if(d.status==='sent'&&d.mid){controls.append(action('Посмотреть сообщение',async()=>{await openSentPreview(d);}));if(!['deleted','unknown','deleting'].includes(d.delete_state))controls.append(action('Удалить из чата',async()=>{const name=state.destinations.find(x=>x.chat_id===d.chat_id)?.name||d.chat_id;if(!confirm('Удалить сообщение '+d.mid+' из «'+name+'» у всех участников? История отправки сохранится.'))return;await request('/sent/'+d.article_id+'/'+d.chat_id,'DELETE').catch(async error=>{await load();throw error;});closeSentPreview();await load();feedback('MAX подтвердил удаление сообщения из чата');}));}row.append(controls);body.append(row);}table.append(body);$('news-deliveries').replaceChildren(state.deliveries.length?table:empty('Отправок ещё нет','Результаты публикаций появятся здесь.'));$('news-logs').replaceChildren(...state.logs.map(l=>{const item=node('div',undefined,'news-log');item.append(node('small',new Date(l.created*1000).toLocaleString()),node('span',l.message));return item;}));if(!state.logs.length)$('news-logs').append(node('p','Журнал пока пуст.'));}
 function renderArchive(){const root=$('news-archive-results');root.replaceChildren();if(!archiveItems.length){root.append(empty('Статей за эту дату не найдено','Выберите другую дату и повторите поиск.'));return;}for(const item of archiveItems){const card=node('article',undefined,'news-archive-item'),info=node('div');info.append(node('strong',item.title));const status=item.status==='not_loaded'?'Ещё не загружалась':item.status==='baseline'?'Отмечена как архив':labels[item.status]||item.status;info.append(node('small',status+' · '+item.day));const link=node('a','Открыть источник');link.href=item.url;link.target='_blank';link.rel='noopener';info.append(link);card.append(info,action('Новый черновик и пересказ',async()=>{if(!state.settings.enabled)throw Error('Сначала включите обработку в настройках парсера');feedback('Создаём отдельный черновик и готовим пересказ…');const result=await(await request('/archive/import','POST',{day:item.day,url:item.url})).json();$('news-filter').value='all';selected=result.id;await load();showView('feed');feedback('Создан новый ручной черновик. Можно редактировать и публиковать, в том числе в прежний канал.');}));root.append(card);}}
 async function load(){state=await(await request('','GET')).json();if(queuePreviewTarget&&queuePreviewTarget.article_id===selected){const a=await(await request('/article/'+selected,'GET')).json();state.articles=state.articles.filter(old=>old.id!==a.id);state.articles.unshift(a);state.deliveries=state.deliveries.filter(d=>d.article_id!==a.id).concat(a.deliveries||[]);}makeSettings();if(!$('news-archive-date').value)$('news-archive-date').value=new Intl.DateTimeFormat('en-CA',{timeZone:state.settings.timezone||'Asia/Anadyr',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());renderStats();renderPublicationStatus();renderDestinations();renderArticles();renderQueue();renderHistory();showView(view);}
 function init(args){env=args;$('news-yandex-setup').onclick=openYandex;document.querySelectorAll('[data-news-view]').forEach(b=>b.onclick=()=>showView(b.dataset.newsView));$('news-search').oninput=renderArticles;$('news-filter').onchange=renderArticles;$('news-destination-search').oninput=renderDestinations;
  function bind(id,fn){const b=$(id);b.onclick=async()=>{b.disabled=true;b.setAttribute('aria-busy','true');try{await fn();}catch(e){feedback(e.message,true);}finally{b.disabled=id==='news-queue-clear'?!(state?.queue||state?.deliveries||[]).some(d=>d.status==='queued'):['news-check','news-import-latest'].includes(id)?!state?.settings.enabled:false;b.removeAttribute('aria-busy');}};}
  bind('news-queue-refresh',async()=>{await load();feedback('Очередь обновлена');});bind('news-queue-clear',async()=>{if(!confirm('Отменить все ожидающие отправки? Посты останутся в черновиках, история сохранится. Новые новости могут поступать дальше.'))return;const result=await(await request('/queue/clear','POST',{})).json();await load();feedback('Очередь очищена. Отменено отправок: '+result.cancelled);});bind('news-archive-search',async()=>{const day=$('news-archive-date').value;if(!day)throw Error('Выберите дату');archiveItems=[];$('news-archive-results').replaceChildren();$('news-archive-status').textContent='Загружаем статьи за выбранную дату…';const result=await(await request('/archive?day='+encodeURIComponent(day),'GET')).json();archiveItems=result.articles;$('news-archive-status').textContent='Дата: '+result.day+' · Найдено статей: '+archiveItems.length;renderArchive();});bind('news-import-latest',async()=>{feedback('Загружаем последнюю статью и готовим черновик…');const result=await(await request('/import-latest')).json();$('news-filter').value='all';selected=result.id;await load();showView('feed');feedback('Создан отдельный черновик последней статьи. Публикация — только вручную, даже если оригинал уже отправлялся.');});bind('news-refresh',async()=>{await load();feedback('Данные обновлены');});bind('news-check',async()=>{feedback('Проверяем источник и готовим пересказы…');await request('/check');await load();feedback(state.scan?.baseline?'Первый запуск завершён: текущие статьи отмечены как архив. Для проверки нажмите «Загрузить последнюю в черновик».':'Проверка завершена. Новых статей: '+(state.scan?.found??0)+'.');});bind('news-connection',async()=>{feedback('Загружаем каналы и группы…');await request('/connection');await load();feedback('Список получателей обновлён');});
  $('news-settings').onsubmit=async e=>{
   e.preventDefault();
   const b=e.currentTarget.querySelector('button[type=submit]');
   if(b.disabled||!$('news-yandex-secret'))return;
   const settings=formValues(),secret=$('news-yandex-secret');
   if(secret.value||settings.provider==='yandex'&&(!state.yandex_key_configured||['provider','yandex_folder_id','yandex_model'].some(k=>settings[k]!==state.settings[k]))){
    const text='Сначала нажмите «Проверить и подключить» или «Сохранить без проверки» в настройках Яндекса.';
    if(settings.provider==='yandex')connectionNotice($('news-yandex-result'),text,true);
    else{feedback('Остался введённый ключ Яндекса. Вернитесь к настройкам Яндекса и сохраните или очистите его.',true);$('news-feedback').scrollIntoView({block:'nearest'});}
    return;
   }
   if(settings.provider==='ollama'){
    settings.yandex_folder_id=state.settings.yandex_folder_id;
    settings.yandex_model=state.settings.yandex_model;
   }
   b.disabled=true;
   try{await request('/settings','PUT',settings);markDirty(false);await load();feedback('Настройки сохранены');}
   catch(e){feedback(e.message,true);}finally{b.disabled=false;}
  };
 }
 function reset(){closeSentPreview();$('news-settings').querySelector('[type=submit]').disabled=false;$('news-yandex-setup').disabled=true;state=null;selected=null;dirty=false;view='feed';archiveItems=[];queuePreviewTarget=null;edits.clear();feedback('');for(const id of ['news-articles','news-detail','news-destinations','news-fields','news-stats','news-deliveries','news-logs','news-scan-status','news-state','news-archive-results','news-archive-status','news-publication-status','news-queue-items','news-queue-count'])$(id).replaceChildren();$('news-unsaved').textContent='Настройки сохранены';$('news-search').value='';$('news-destination-search').value='';$('news-filter').value='draft';$('news-archive-date').value='';}
 return {init,load,reset};
})();
