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
    if(role==='assistant' && text)formatReply(row,text);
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
  // Format once after streaming. The only rendered nodes come from this fixed
  // subset of Markdown. Raw HTML, remote images and links remain inert text.
  const jsWords='async await break case catch class const continue default else export extends false finally for from function if import in instanceof let new null of return static switch this throw true try typeof undefined var while yield';
  const languages=[
    ['Python','python py','#','and as assert async await break class continue def del elif else except False finally for from if import in is lambda None not or pass raise return True try while with yield'],
    ['JavaScript','js javascript jsx','//',jsWords],
    ['TypeScript','ts typescript tsx','//',jsWords+' interface number string type readonly'],
    ['Shell','bash sh shell zsh','#','case do done echo elif else esac exit export fi for function if in local return set then until while'],
    ['SQL','sql','--','all alter and as asc by case count create delete desc distinct drop else end exists false from group having in index inner insert into is join left like limit not null offset on or order outer right select set table then true union update values when where with'],
    ['JSON','json',null,'false null true']
  ].map(([label,aliases,comment,keywords])=>({
    label,aliases:aliases.split(' '),comment,keywords:new Set(keywords.split(' '))
  }));
  function highlight(code,source,language,budget){
    if(!language || !budget.tokens){code.textContent=source;return;}
    const tokens=/"(?:[^"\\\n]|\\.)*"?|'(?:[^'\\\n]|\\.)*'?|\/\/|--|#|[A-Za-z_$][\w$]*|\d+(?:\.\d+)?/g;
    let start=0;
    for(const match of source.matchAll(tokens)){
      const token=match[0],index=match.index;
      if(index<start)continue;
      let end=index+token.length,kind;
      if(token===language.comment){
        kind='comment';
        end=source.indexOf('\n',index);
        if(end===-1)end=source.length;
      }else if(/^["']/.test(token))kind='string';
      else if(/^\d/.test(token))kind='number';
      else if(language.keywords.has(language.label==='SQL'?token.toLowerCase():token))kind='keyword';
      else if(source[end]==='(')kind='call';
      else continue;
      if(index>start)code.append(source.slice(start,index));
      code.append(note(source.slice(index,end),'ai-token-'+kind));
      start=end;
      if(--budget.tokens===0)break;
    }
    code.append(source.slice(start));
  }
  function codeBlock(source,syntax,budget){
    const language=languages.find(item=>item.aliases.includes(syntax.toLowerCase()));
    const block=document.createElement('div'),bar=document.createElement('div');
    block.className='ai-code-block';bar.className='ai-code-toolbar';
    bar.append(note(language?.label||syntax||'Код','ai-code-label'),copyButton(source,true));
    const pre=document.createElement('pre'),code=document.createElement('code');
    highlight(code,source,language,budget);
    pre.append(code);block.append(bar,pre);
    return block;
  }
  function inline(parent,source){
    const markup=/`([^`\n]+)`|\*\*([^*\n]+)\*\*|__([^_\n]+)__/g;
    let start=0;
    for(const match of source.matchAll(markup)){
      if(match.index>start)parent.append(source.slice(start,match.index));
      const el=document.createElement(match[1]?'code':'strong');
      el.textContent=match[1]||match[2]||match[3];
      parent.append(el);
      start=match.index+match[0].length;
    }
    if(start<source.length)parent.append(source.slice(start));
  }
  function formatReply(row,source){
    row.querySelector('.ai-chat-meta').append(copyButton(source,false));
    // Bound rich rendering for pathological output and large conversation histories.
    // The full plain text and original copy action remain available in all cases.
    if(source.length>32768 || !/[`]|\*\*|__|^ {0,3}(?:#|[-*+]|\d+[.)]|~~~)/m.test(source))return;
    const lines=source.replace(/\r\n?/g,'\n').split('\n');
    if(lines.length>500 || (source.match(/[`*_]/g)||[]).length>1200)return;
    const fragment=document.createDocumentFragment(),budget={tokens:400};
    let list=null,paragraph=null;
    for(let i=0;i<lines.length;i++){
      const line=lines[i];
      const fence=/^ {0,3}(```|~~~)[ \t]*([\w+.#-]{0,24})[ \t]*$/.exec(line);
      const bullet=/^ {0,3}(?:[-+*]|(\d{1,5})[.)])[ \t]+(.+)/.exec(line);
      const title=/^ {0,3}(#{1,6})[ \t]+(.+)/.exec(line);
      if(!bullet)list=null;
      if(fence||bullet||title||!line.trim())paragraph=null;
      if(fence){
        const start=++i;
        while(i<lines.length && lines[i].trim()!==fence[1])i++;
        fragment.append(codeBlock(lines.slice(start,i).join('\n'),fence[2],budget));
      }else if(title){
        const h=document.createElement('h'+Math.min(6,title[1].length+2));
        inline(h,title[2]);fragment.append(h);
      }else if(bullet){
        const kind=bullet[1]?'ol':'ul';
        if(list?.localName!==kind){
          list=document.createElement(kind);
          if(bullet[1])list.start=Number(bullet[1]);
          fragment.append(list);
        }
        const li=document.createElement('li');
        inline(li,bullet[2]);list.append(li);
      }else if(line.trim()){
        if(!paragraph){
          paragraph=document.createElement('p');fragment.append(paragraph);
        }else paragraph.append('\n');
        inline(paragraph,line);
      }
    }
    if(!fragment.childElementCount)return;
    const text=row.querySelector('.ai-chat-text');
    text.classList.add('ai-markdown');
    text.replaceChildren(fragment);
  }
  function copyButton(source,code){
    const copy=document.createElement('button');
    const label=code?'Копировать код':'Копировать';
    copy.type='button';copy.className=code?'ai-code-copy':'ai-chat-copy';copy.textContent=label;
    copy.onclick=async()=>{
      try{await navigator.clipboard.writeText(source);}
      catch{
        if(!copy.isConnected)return;
        // Plain HTTP on a LAN may not have the Clipboard API. Select the original
        // text instead of copying rendered labels or stripped Markdown.
        const raw=document.createElement('textarea');
        raw.value=source;raw.readOnly=true;raw.className='ai-copy-source';
        raw.setAttribute('aria-label','Текст для копирования');
        copy.closest('.ai-code-block,.ai-chat-message').append(raw);
        raw.focus({preventScroll:true});raw.select();
        let copied=false;
        try{copied=document.execCommand('copy');}catch{}
        if(!copied){
          raw.onblur=()=>{raw.remove();copy.textContent=label;};
          copy.textContent='Выделено · Ctrl+C';return;
        }
        raw.remove();copy.focus({preventScroll:true});
      }
      copy.textContent='Скопировано';
      setTimeout(()=>{copy.textContent=label;},1800);
    };
    return copy;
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
            const scroll=follow();
            addTiming(row,part.first_ms);
            formatReply(row,text.data);
            while(messages.childElementCount>100)messages.firstElementChild.remove();
            const notices=[];
            if(part.fallback)notices.push('Для «Турбо» нужна модель Qwen 1.5B. Пока она не установлена, отвечает Qwen 3B.');
            if(part.truncated)notices.push('Ответ достиг лимита длины. Можно попросить ИИ продолжить.');
            status(notices.join(' '));
            if(scroll)bottom();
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
