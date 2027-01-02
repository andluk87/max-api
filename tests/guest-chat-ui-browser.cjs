// Run with a fresh local MAX API and a disposable DATA_DIR. Only model replies are mocked.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');

(async()=>{
 const base=new URL(process.env.BASE_URL||'http://127.0.0.1:19549').origin;
 assert.ok(['127.0.0.1','localhost','[::1]'].includes(new URL(base).hostname));
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.CHROMIUM_PATH});
 try{
  const admin=await browser.newPage(),guest=await browser.newPage({viewport:{width:1366,height:900}});
  const errors=[],name='Чат '+Date.now();
  let replies=0;
  for(const page of [admin,guest]){
   page.setDefaultTimeout(15000);
   page.on('pageerror',e=>errors.push(e.name));
   await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.origin!==base||req.url().includes('maxchat_')||req.headers().referer?.includes('maxchat_')){
     errors.push('Unexpected request destination or token exposure');
     return route.abort();
    }
    if(page===guest&&url.pathname.startsWith('/api/')&&url.pathname!=='/api/ai-chat'){
     errors.push('Unexpected guest API route');
     return route.abort();
    }
    if(url.pathname==='/api/ai-chat'&&req.method()==='POST'){
     replies++;
     assert.ok(req.headers().authorization?.startsWith('Bearer maxchat_'));
     assert.equal(req.postDataJSON().model,'qwen2.5:1.5b');
     return route.fulfill({contentType:'application/x-ndjson',body:'{"delta":"Тестовый ответ"}\n{"done":true,"revision":1,"truncated":true,"first_ms":724,"fallback":true}\n'});
    }
    return route.continue();
   });
  }
  await admin.goto(base);
  await admin.locator('#key').fill('browser-test-key-000000000000000000000');
  await admin.locator('#unlock').click();
  await admin.locator('#tab-admin').click();
  await admin.locator('#chat-link-name').fill(name);
  await admin.locator('#chat-link-create button').click();
  const field=admin.locator('#chat-link-url');
  await field.waitFor();
  const link=await field.inputValue();
  assert.ok(link.startsWith(base+'/chat#maxchat_'));
  await admin.locator('#chat-link-hide').click();
  assert.equal(await field.inputValue(),'');
  const input=guest.locator('#ai-chat-input'),error=guest.locator('#guest-error');
  const open=async()=>{
   await guest.goto(link);
   await guest.locator('#ai-chat-empty').waitFor();
   assert.ok(guest.url()===base+'/chat');
   assert.equal(await guest.locator('nav,#workspace,#loginview,#panel-news,#panel-relays,#panel-admin,#panel-connect,script[src="/ui/app.js"]').count(),0);
   assert.equal(await guest.evaluate(()=>JSON.stringify(localStorage).includes('maxchat_')),false);
  };
  const layout=async width=>{
   await guest.setViewportSize({width,height:width>600?900:812});
   assert.equal(await guest.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   for(const selector of ['#ai-chat-model','#ai-chat-input','#ai-chat-send','#guest-close']){
    const box=await guest.locator(selector).boundingBox();
    assert.ok(box&&box.x>=0&&box.x+box.width<=width,selector+' outside viewport');
   }
   if(process.env.GUEST_UI_SCREENSHOTS)await guest.screenshot({path:process.env.GUEST_UI_SCREENSHOTS+'/guest-'+width+'.png'});
  };
  await guest.goto(base+'/chat#bad-link');
  await error.waitFor();
  assert.ok(guest.url()===base+'/chat');
  await open();
  await layout(1366);
  await layout(375);
  await layout(320);
  await guest.reload();
  await guest.locator('#ai-chat-empty').waitFor();
  assert.ok(guest.url()===base+'/chat');
  const model=guest.locator('#ai-chat-model');
  assert.equal(await model.inputValue(),'qwen2.5:1.5b');
  assert.deepEqual(await model.locator('option').allTextContents(),['Турбо · Qwen 1.5B','Быстро · Qwen 3B','Обдумать · Qwen3 8B']);
  await input.fill('Привет!');
  await input.press('Enter');
  await guest.getByText('Тестовый ответ',{exact:true}).waitFor();
  assert.equal(replies,1);
  const timing=guest.locator('.ai-chat-latency');
  await timing.waitFor();
  assert.equal(await timing.innerText(),'Начало за 0,7 с');
  const status=await guest.locator('#ai-chat-status').textContent();
  assert.match(status,/отвечает Qwen 3B/);
  assert.match(status,/лимита длины/);
  assert.ok(await guest.locator('#ai-chat-log').evaluate(el=>el.scrollWidth<=el.clientWidth));
  await guest.setViewportSize({width:1366,height:900});
  assert.equal(await timing.innerText(),'Начало ответа за 0,7 с');
  await guest.locator('#guest-close').click();
  await error.waitFor();
  assert.equal(await guest.locator('.ai-chat-message').count(),0);
  await guest.reload();
  await error.waitFor();
  assert.equal(await guest.locator('#guest-room').isVisible(),false);

  await open();
  const revoke=admin.locator('#chat-link-list>div').filter({hasText:name}).getByRole('button',{name:'Отозвать'});
  admin.once('dialog',d=>d.accept());
  await revoke.click();
  await revoke.waitFor({state:'detached'});
  const [denied]=await Promise.all([guest.waitForResponse(r=>r.url()===base+'/api/ai-chat'),guest.reload()]);
  assert.equal(denied.status(),401);
  await error.filter({hasText:'отозвана'}).waitFor();
  assert.equal(await guest.evaluate(()=>JSON.stringify(sessionStorage).includes('maxchat_')),false);
  assert.equal(await guest.locator('#guest-room').isVisible(),false);
  assert.deepEqual(errors,[]);
  console.log('Guest chat passed: standalone layout, link creation, refresh, exit, invalid and revoked links');
 }finally{await browser.close();}
})().catch(err=>{console.error(String(err.stack||err).replace(/maxchat_[\w-]+/g,'[redacted]'));process.exitCode=1;});
