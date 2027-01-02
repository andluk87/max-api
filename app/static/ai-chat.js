'use strict';
window.AIChatUI=(()=>{
  const byId=name=>document.getElementById('ai-chat-'+name);
  const input=byId('input'), model=byId('model'), log=byId('log'), messages=byId('messages');
  const labels={
    'qwen2.5:1.5b':'Турбо · Qwen 1.5B',
    'qwen2.5:3b':'Быстро · Qwen 3B',
    'qwen3:8b':'Обдумать · Qwen3 8B'
  };
  let api, active=null, revision=null, busy=false, poll;

  function status(text='',error=false){
    const box=byId('status');
    box.textContent=text;
    box.classList.toggle('ai-chat-error',error);
  }
  function controls(){
    const sending=active?.kind==='send', waiting=sending || busy || active?.kind==='stop';
    const available=!active && !busy && revision!==null;
    model.disabled=!available;
    const deep=model.value==='qwen3:8b';
    byId('mode-note').hidden=!deep;
    model.parentElement.classList.toggle('deep',deep);
    byId('clear').disabled=!available || !messages.childElementCount;
    byId('stop').hidden=!waiting;
    byId('stop').disabled=!!active && !sending;
    byId('send').hidden=waiting;
    byId('send').disabled=!available || !model.value || !input.value.trim();
    byId('count').textContent=input.value.length+' / 4000';
    input.disabled=!available;
    byId('empty').hidden=waiting || messages.childElementCount>0 || revision===null;
    byId('reload').hidden=!!active || revision!==null;
    log.setAttribute('aria-busy',String(waiting));
  }
  function resize(){
    input.style.height='auto';
    if(input.scrollHeight)input.style.height=input.scrollHeight+'px';
  }
  function begin(kind){
    clearTimeout(poll);
    const task={kind,controller:new AbortController()};
    active=task;
    controls();
    return task;
  }
  function reset(){
    clearTimeout(poll);
    active?.controller.abort();
    active=null;revision=null;busy=false;
    model.replaceChildren();messages.replaceChildren();
    input.value='';resize();status();controls();
  }
  function bottom(){log.scrollTop=log.scrollHeight;}
  function follow(){
    return log.scrollHeight-log.scrollTop-log.clientHeight<80;
  }
  function note(text,cls){
    const el=document.createElement('span');
    el.className=cls;el.textContent=text;
    return el;
  }
  function addMessage(role,text,created){
    const row=document.createElement('article');
    row.className='ai-chat-message';row.dataset.role=role;
    const meta=document.createElement('div');meta.className='ai-chat-meta';
    meta.append(note(role==='user'?'Вы':'ИИ','ai-chat-author'));
    if(created){
      const date=new Date(created*1000);
      const time=note(date.toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'}),'ai-chat-time');
      time.title=date.toLocaleString('ru-RU');meta.append(time);
    }
    const content=document.createElement('div');content.className='ai-chat-text';content.textContent=text;
    row.append(meta,content);messages.append(row);
    if(role==='assistant' && text)addCopy(row);
    return row;
  }
  function addTiming(row,ms){
    if(!Number.isFinite(ms) || ms<0)return;
    const elapsed=ms<100 ? (ms<1?'<1':Math.round(ms))+' мс'
      : (ms/1000).toLocaleString('ru-RU',{maximumFractionDigits:ms<60000?1:0,useGrouping:false})+' с';
    const timing=note('Начало','ai-chat-latency');
    timing.append(note(' ответа','d-none d-sm-inline'),' за '+elapsed);
    timing.title=timing.textContent;
    row.querySelector('.ai-chat-meta').append(timing);
  }
  function addCopy(row){
    const copy=document.createElement('button');
    copy.type='button';copy.className='ai-chat-copy';copy.textContent='Копировать';
    copy.onclick=async()=>{
      const content=row.querySelector('.ai-chat-text');
      try{await navigator.clipboard.writeText(content.textContent);}
      catch{
        if(!row.isConnected)return;
        const range=document.createRange(),selection=window.getSelection();
        range.selectNodeContents(content);selection.removeAllRanges();selection.addRange(range);
        let copied=false;
        try{copied=document.execCommand('copy');}catch{}
        if(!copied){copy.textContent='Текст выделен · Ctrl+C';return;}
        selection.removeAllRanges();
      }
      copy.textContent='Скопировано';
      setTimeout(()=>{copy.textContent='Копировать';},1800);
    };
    row.querySelector('.ai-chat-meta').append(copy);
  }
  function render(data){
    const selected=model.value;
    model.replaceChildren(...data.models.map(id=>new Option(labels[id] || id,id)));
    model.value=data.models.includes(selected)?selected:data.model;
    if(!model.value && model.options.length)model.selectedIndex=0;
    messages.replaceChildren();
    for(const entry of data.messages)addMessage(entry.role,entry.content,entry.created);
    revision=data.revision;
    busy=!!data.busy;
  }
  async function load(message='',error=false){
    if(active)return;
    const task=begin('load');
    if(!busy)status('Загружаем историю…');
    try{
      const data=await (await api('ai-chat','GET',undefined,{signal:task.controller.signal})).json();
      if(active!==task)return;
      render(data);
      status(busy?'Готовится ответ в другой вкладке…':message,!busy && error);
      if(busy)poll=setTimeout(()=>{if(!document.getElementById('panel-ai-chat').hidden)load();},2000);
    }catch(e){
      if(active!==task)return;
      revision=null;busy=false;
      status('Не удалось загрузить чат. '+e.message,true);
    }finally{
      if(active===task){active=null;controls();resize();bottom();}
    }
  }

  // A JSON line and a UTF-8 character may both span several network chunks.
  async function readAnswer(response,task,row){
    const reader=response.body.getReader(),decoder=new TextDecoder();
    const text=document.createTextNode('');
    row.querySelector('.ai-chat-text').append(text);
    let pending='';
    try{
      while(active===task){
        const {value,done}=await reader.read();
        if(active!==task)return;
        pending+=decoder.decode(value,{stream:!done});
        const lines=pending.split('\n');
        pending=done?'':lines.pop();
        for(const line of lines){
          if(!line.trim())continue;
          let part;
          try{part=JSON.parse(line);}catch{throw Error('Не удалось прочитать ответ сервера.');}
          if(part.error)throw Error(part.error);
          if(part.thinking && !text.length)status('Обдумываю…');
          if(typeof part.delta==='string' && part.delta){
            const scroll=follow();
            if(!text.length)status('Печатаю…');
            text.appendData(part.delta);
            if(scroll)bottom();
          }
          if(part.done){
            if(!text.length || !Number.isInteger(part.revision))throw Error('Получен неполный ответ.');
            revision=part.revision;
            addTiming(row,part.first_ms);
            addCopy(row);
            while(messages.childElementCount>100)messages.firstElementChild.remove();
            const notices=[];
            if(part.fallback)notices.push('Для «Турбо» нужна модель Qwen 1.5B. Пока она не установлена, отвечает Qwen 3B.');
            if(part.truncated)notices.push('Ответ достиг лимита длины. Можно попросить ИИ продолжить.');
            status(notices.join(' '));
            return;
          }
        }
        if(done)throw Error('Соединение прервалось до завершения ответа.');
      }
    }finally{reader.cancel().catch(()=>{});}
  }
  async function send(event){
    event.preventDefault();
    if(byId('send').disabled)return;
    const message=input.value.trim(),payload={message,model:model.value,revision};
    const task=begin('send');task.draft=input.value;
    input.value='';resize();controls();
    addMessage('user',message,Date.now()/1000);
    const reply=addMessage('assistant','',Date.now()/1000);
    status('Готовлю ответ…');bottom();
    try{
      const response=await api('ai-chat','POST',payload,{stream:true,signal:task.controller.signal});
      if(active!==task)return;
      await readAnswer(response,task,reply);
      if(active!==task)return;
      active=null;controls();input.focus({preventScroll:true});
    }catch(e){
      if(active!==task)return;
      task.controller.abort();active=null;
      input.value=task.draft;
      reply.previousElementSibling.remove();reply.remove();
      await load('Не удалось завершить ответ. '+e.message,true);
    }
  }
  async function change(kind){
    const stopping=kind==='stop';
    if(byId(kind).disabled || byId(kind).hidden)return;
    if(!stopping && !confirm('Удалить всю историю этого чата на сервере? Вернуть сообщения не получится.'))return;
    const previous=active,task=begin(kind);
    status(stopping?'Останавливаю ответ…':'Очищаем чат…');
    let message=stopping?'Ответ остановлен.':'История чата очищена.',error=false;
    const timeout=setTimeout(()=>task.controller.abort(),12000);
    try{
      await api(stopping?'ai-chat/stop':'ai-chat',stopping?'POST':'DELETE',undefined,{signal:task.controller.signal});
      if(active!==task)return;
      if(!stopping)messages.replaceChildren();
    }catch(e){
      error=true;message=(stopping?'Не удалось подтвердить остановку. ':'Не удалось очистить чат. ')+e.message;
    }finally{
      clearTimeout(timeout);
      previous?.controller.abort();
    }
    if(active!==task)return;
    if(previous?.draft)input.value=previous.draft;
    active=null;busy=false;
    await load(message,error);
  }
  function init(env){
    api=env.api;
    byId('form').onsubmit=send;
    byId('stop').onclick=()=>change('stop');
    byId('clear').onclick=()=>change('clear');
    byId('reload').onclick=()=>load();
    model.onchange=controls;
    input.oninput=()=>{resize();controls();};
    input.onkeydown=event=>{
      if(event.key==='Enter' && !event.shiftKey && !event.isComposing){
        event.preventDefault();
        if(!byId('send').disabled)byId('form').requestSubmit();
      }
    };
    document.querySelectorAll('.ai-chat-example').forEach(button=>button.onclick=()=>{
      if(input.disabled)return;
      input.value=button.dataset.prompt+(button.dataset.prompt.endsWith(' ')?'':'\n');
      resize();controls();input.focus();
    });
    reset();
  }
  return {init,load,reset};
})();
