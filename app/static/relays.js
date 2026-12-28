'use strict';
(()=>{
  let env,id=null,chatCount=0;
  const $=x=>document.getElementById(x);
  const sources={list:'relaysources',prefix:'relay',ids:new Set()};
  const recipients={list:'relaydestinations',prefix:'relaydest',ids:new Set()};
  const name=c=>'['+({CHAT:'Группа',DIALOG:'Личное',CHANNEL:'Канал'}[c.type] || 'Чат')+'] '+(c.display_name || c.title || c.id);
  const chatName=(chats,k)=>name(chats.get(k) || {id:k});
  const destinationIds=rule=>(rule.destination_chat_ids ?? (rule.destination==null?[]:[rule.destination])).map(String);
  function options(){
    $('relaycopyoptions').hidden=$('relaymode').value!=='copy';
    $('relaylinkoptions').hidden=!$('relayaddsource').checked;
  }
  function selectedNames(picker,chats){
    $(picker.prefix+'count').textContent=(picker===sources?'Выбрано источников: ':'Выбрано получателей: ')+picker.ids.size;
    $(picker.prefix+'selectednames').textContent=[...picker.ids].map(k=>chatName(chats,k)).join(' · ');
  }
  function renderChoices(picker,other,chats){
    const list=$(picker.list),query=$(picker.prefix+'search').value.trim().toLocaleLowerCase();
    const checked=list.closest('fieldset').querySelectorAll('.relayfilters input:checked');
    const types=new Set([...checked].map(input=>input.value));
    const all=new Map(chats);
    // Keep saved chats removable even before the directory has loaded.
    picker.ids.forEach(k=>{if(!all.has(k))all.set(k,{id:k});});
    list.replaceChildren();
    all.forEach((c,k)=>{
      if(c.type && !types.has(c.type))return;
      if(query && !(name(c)+' '+k).toLocaleLowerCase().includes(query))return;
      const label=document.createElement('label');label.className='checkline';
      const check=document.createElement('input');
      check.type='checkbox';check.id=picker.list+'-'+k;check.value=k;
      check.checked=picker.ids.has(k);check.disabled=other.ids.has(k);
      check.onchange=()=>{
        if(check.checked && picker.ids.size>=100){
          check.checked=false;env.notice('В каждом списке можно выбрать до 100 чатов.');return;
        }
        if(check.checked)picker.ids.add(k);else picker.ids.delete(k);
        const opposite=$(other.list+'-'+k);
        if(opposite)opposite.disabled=check.checked;
        selectedNames(picker,chats);
      };
      const text=document.createElement('span');text.textContent=name(c);
      label.append(check,text);list.append(label);
    });
    if(!list.children.length)list.textContent=all.size?'Ничего не найдено':'Нажмите «Загрузить чаты»';
    selectedNames(picker,chats);
  }
  function render(chats=env.allChats()){
    chatCount=chats.size;
    renderChoices(sources,recipients,chats);
    renderChoices(recipients,sources,chats);
  }
  function edit(rule={}){
    id=rule.id || null;
    sources.ids=new Set((rule.source_chat_ids || []).map(String));
    recipients.ids=new Set(destinationIds(rule));
    $('relaytitle').value=rule.title || '';
    $('relaymode').value=rule.mode || 'copy';
    $('relayaddsource').checked=rule.add_source!==false;
    $('relaylinktarget').value=rule.link_target || (id?'message':'chat');
    $('relayinterval').value=rule.interval ?? 5;
    $('relayenabled').checked=!!rule.enabled;
    $('relaysearch').value='';$('relaydestsearch').value='';
    $('relayform').querySelectorAll('.relayfilters input').forEach(input=>input.checked=true);
    options();render();
  }
  async function load(){
    const data=await (await env.api('relays')).json(),chats=env.allChats();
    if(chats.size!==chatCount)render(chats);
    $('relaylist').replaceChildren();
    $('relaystatus').textContent=data.error || (data.connected?'MAX подключён. Включённые правила отслеживают новые сообщения.':'MAX отключён. Новые сообщения поступят после подключения. Очередь сохранена.');
    if(!data.relays.length)$('relaylist').textContent='Правил пока нет.';
    data.relays.forEach(rule=>{
      const box=document.createElement('article');box.className='incomingcard';
      const title=document.createElement('p');
      title.textContent=rule.title+' · '+(rule.mode==='forward'?'Переслать':'Создать новое')+' · '+(rule.enabled?'Включено':'Выключено');
      const route=document.createElement('p');
      route.textContent=rule.source_chat_ids.map(k=>chatName(chats,String(k))).join(', ')+' → '+destinationIds(rule).map(k=>chatName(chats,k)).join(', ');
      box.append(title,route,env.uiButton('Открыть',()=>{edit(rule);$('relaytitle').focus();}),env.uiButton(rule.enabled?'Выключить':'Включить',async()=>{
        await env.api('relays/'+rule.id+'/enabled','PATCH',{enabled:!rule.enabled});if(id===rule.id)$('relayenabled').checked=!rule.enabled;await load();env.notice(rule.enabled?'Правило выключено. Ожидающие отправки отменены.':'Правило включено. Пересылаются только новые сообщения.');
      }),env.uiButton('Удалить',async()=>{if(!confirm('Удалить правило и отменить ожидающие отправки?'))return;await env.api('relays/'+rule.id,'DELETE');if(id===rule.id)edit();await load();},'danger'));$('relaylist').append(box);
    });
  }
  async function loadJobs(){
    const data=await (await env.api('relays?include_jobs=true&limit=100')).json(),chats=env.allChats();
    $('relayruns').replaceChildren();
    const states={skipped_repost:'Перепост пропущен',skipped_duplicate:'Дубль пропущен',pending:'В очереди',sending:'Отправляется',sent:'Отправлено',failed:'Ошибка',unknown:'Результат неизвестен',cancelled:'Отменено'};
    if(!data.jobs.length)$('relayruns').textContent='Новых сообщений для пересылки пока нет.';
    data.jobs.forEach(job=>{
      const p=document.createElement('p');
      const destination=job.destination==null?'':' → '+chatName(chats,String(job.destination));
      p.textContent=job.title+' · '+chatName(chats,String(job.chat_id))+destination+' · '+(states[job.state] || job.state)+(job.error?' · '+job.error:'');
      $('relayruns').append(p);
    });
  }
  function init(args){
    env=args;$('relayruns').textContent='Нажмите кнопку, чтобы посмотреть результаты.';
    $('relaymode').onchange=options;$('relayaddsource').onchange=options;
    for(const picker of [sources,recipients]){
      const filter=()=>renderChoices(picker,picker===sources?recipients:sources,env.allChats());
      $(picker.prefix+'search').oninput=filter;
      $(picker.list).closest('fieldset').querySelectorAll('.relayfilters input').forEach(input=>input.onchange=filter);
    }
    $('relayloadjobs').onclick=async()=>{const b=$('relayloadjobs');b.disabled=true;try{await loadJobs();}catch(e){env.notice(e.message);}finally{b.disabled=false;}};
    $('relaynew').onclick=()=>edit();
    $('relayrefresh').onclick=()=>load().catch(e=>env.notice(e.message));
    $('relaychats').onclick=async()=>{try{await env.loadChats();render();}catch(e){env.notice(e.message);}};
    $('relayform').onsubmit=async e=>{e.preventDefault();const button=e.submitter || e.currentTarget.querySelector('[type=submit]');button.disabled=true;try{
      if(!sources.ids.size)throw Error('Выберите хотя бы один исходный чат');
      if(!recipients.ids.size)throw Error('Выберите хотя бы одного получателя');
      if([...sources.ids].some(k=>recipients.ids.has(k)))throw Error('Один чат нельзя выбрать и источником, и получателем');
      const body={mode:$('relaymode').value,add_source:$('relayaddsource').checked,link_target:$('relaylinktarget').value,title:$('relaytitle').value.trim(),interval:Number($('relayinterval').value),source_chat_ids:[...sources.ids],destination_chat_ids:[...recipients.ids],enabled:$('relayenabled').checked};
      const rule=await (await env.api('relays'+(id?'/'+id:''),id?'PUT':'POST',body)).json();id=rule.id;await load();env.notice(rule.enabled?'Правило сохранено и включено. Ожидаются новые сообщения.':'Правило сохранено и выключено');
    }catch(e){env.notice(e.message);}finally{button.disabled=false;}};edit();
  }
  function fromChat(chatId){
    const key=String(chatId);env.showTab('relays');
    if(recipients.ids.has(key)){env.notice('Сначала снимите отметку с этого чата в списке получателей.');return;}
    if(!sources.ids.has(key) && sources.ids.size>=100){env.notice('Можно выбрать до 100 источников.');return;}
    sources.ids.add(key);render();env.notice('Чат добавлен в источники. Выберите получателей, сохраните и включите правило.');
  }
  globalThis.RelayUI={init,load,fromChat};
})();
