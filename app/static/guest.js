'use strict';
(()=>{
  const storage='ai-chat-guest', room=document.getElementById('guest-room'), error=document.getElementById('guest-error');
  let key='',epoch=0;
  function save(value){
    try{
      if(value)sessionStorage.setItem(storage,value);
      else sessionStorage.removeItem(storage);
    }catch{}
  }
  function close(message){
    epoch++;key='';save('');
    AIChatUI.reset();
    room.hidden=true;error.hidden=false;
    document.getElementById('guest-message').textContent=message;
  }
  async function api(path,method='GET',body,{signal}={}){
    const current=epoch;
    if(!key||!['ai-chat','ai-chat/stop'].includes(path))throw Error('Нужна индивидуальная ссылка');
    const headers={Authorization:'Bearer '+key};
    if(body)headers['Content-Type']='application/json';
    const response=await fetch('/api/'+path,{method,signal,headers,cache:'no-store',redirect:'error',
      credentials:'omit',body:body?JSON.stringify(body):undefined});
    if(current!==epoch)throw Error('Чат закрыт');
    if(response.ok)return response;
    if([401,403].includes(response.status)){
      close('Ссылка недействительна или отозвана. Попросите администратора создать новую.');
      throw Error('Нет доступа к чату');
    }
    const data=await response.json().catch(()=>({}));
    throw Error(typeof data.detail==='string'?data.detail:'Ошибка чата, HTTP '+response.status);
  }
  function open(){
    epoch++;AIChatUI.reset();
    let value=location.hash.slice(1);
    if(value)history.replaceState(null,'',location.pathname);
    else try{value=sessionStorage.getItem(storage)||'';}catch{}
    if(!/^maxchat_[A-Za-z0-9_-]{43}$/.test(value)){
      close('Откройте индивидуальную ссылку, которую выдал администратор.');return;
    }
    key=value;save(value);
    error.hidden=true;room.hidden=false;
    AIChatUI.load();
  }
  AIChatUI.init({api});
  document.getElementById('guest-close').onclick=()=>close('Чат закрыт. Чтобы вернуться, откройте свою ссылку.');
  window.addEventListener('hashchange',open);
  window.addEventListener('pagehide',()=>{epoch++;AIChatUI.reset();});
  window.addEventListener('pageshow',event=>{if(event.persisted)open();});
  open();
})();
