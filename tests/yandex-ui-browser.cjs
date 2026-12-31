// Use an isolated local server, an empty DATA_DIR and the test API key below.
// Playwright intercepts both paid routes. The simulated connection writes only
// to the local /yandex-key and /settings endpoints, without contacting Yandex.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const base=process.env.BASE_URL||'http://127.0.0.1:18089';
 assert.ok(['127.0.0.1','localhost','[::1]'].includes(new URL(base).hostname));
 const key='browser-test-key-000000000000000000000',headers={Authorization:'Bearer '+key};
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const readState=async()=> (await page.request.get(base+'/api/news',{headers})).json();
  const initial=await readState();
  assert.equal(initial.settings.provider,'ollama');
  assert.equal(initial.yandex_key_configured,false);
  const credentials={folder_id:'test-folder',model:'yandexgpt/latest',key:'browser-dummy-private-key'};
  const attempts=[];
  let aiTests=0,reloads=0;
  page.on('request',r=>{if(r.url()===base+'/api/news'&&r.method()==='GET')reloads++;});
  await page.route('**/api/news/ai',route=>{aiTests++;return route.abort();});
  await page.route('**/api/news/yandex-connect',async route=>{
   const request=route.request(),body=request.postDataJSON();
   attempts.push({method:request.method(),body});
   if(attempts.length===1)return route.fulfill({status:422,json:{detail:'Яндекс отклонил API-ключ'}});
   const settings={...(await readState()).settings,provider:'yandex',yandex_folder_id:body.folder_id,yandex_model:body.model};
   if(body.key)await page.request.put(base+'/api/news/yandex-key',{headers,data:{key:body.key},failOnStatusCode:true});
   await page.request.put(base+'/api/news/settings',{headers,data:settings,failOnStatusCode:true});
   const checked=body.check!==false;
   const message=checked?'Яндекс отвечает. Подключение сохранено.':'Настройки Яндекса сохранены без проверки.';
   return route.fulfill({json:{provider:'yandex',configured:true,folder_id:body.folder_id,models:[body.model],checked,message}});
  });
  await page.goto(base);await page.locator('#key').fill(key);await page.locator('#unlock').click();await page.locator('#workspace').waitFor();
  await page.locator('#tab-news').click();await page.locator('[data-news-view=settings]').click();
  const provider=page.locator('#news-field-provider'),folder=page.locator('#news-field-yandex_folder_id');
  const secret=page.locator('.news-cloud-settings input[type=password]'),length=page.locator('#news-field-length');
  const submit=page.locator('#news-settings button[type=submit]'),connect=page.locator('#news-yandex-connect');
  const result=page.locator('#news-yandex-result');
  await provider.waitFor();
  assert.equal(await provider.inputValue(),'ollama');
  assert.equal(await folder.isVisible(),false);
  await provider.selectOption('yandex');
  assert.equal(await page.locator('#news-field-ollama').isVisible(),false);
  assert.equal(await folder.isVisible(),true);
  const model=page.locator('#news-field-yandex_model');
  assert.equal(await model.inputValue(),'aliceai-llm');
  await provider.selectOption('ollama');
  await page.locator('[data-news-view=feed]').click();
  await page.locator('#news-yandex-setup').click();
  assert.equal(await provider.inputValue(),'yandex');
  assert.equal(await model.inputValue(),credentials.model);
  assert.equal(await folder.evaluate(e=>document.activeElement===e),true);
  await length.fill('750');
  await folder.fill(credentials.folder_id);
  await secret.fill(credentials.key);
  await submit.click();
  await page.waitForFunction(()=>!document.querySelector('#news-settings button[type=submit]').disabled);
  assert.equal(await secret.inputValue(),credentials.key);
  assert.match(await result.textContent(),/Проверить и подключить/);
  assert.equal(attempts.length,0);assert.equal(aiTests,0);

  await page.setViewportSize({width:375,height:667});
  const beforeConnect=reloads;
  for(const [index,expected] of ['отклонил','Яндекс отвечает'].entries()){
   await connect.click();
   await page.waitForFunction(text=>document.getElementById('news-yandex-result').textContent.includes(text),expected);
   assert.equal(await result.isVisible(),true);
   const bounds=await result.boundingBox();
   assert.ok(bounds.x>=0&&bounds.x+bounds.width<=375&&bounds.y<667&&bounds.y+bounds.height>0,'Connection feedback must be visible on mobile');
   assert.equal(attempts.length,index+1);
   assert.deepEqual(attempts[index],{method:'POST',body:credentials});
   assert.equal(reloads,beforeConnect);
   assert.equal(await length.inputValue(),'750');
   assert.equal(await secret.inputValue(),index===0?credentials.key:'');
   const state=await readState();
   assert.equal(state.yandex_key_configured,index===1);
   assert.equal(JSON.stringify(state).includes(credentials.key),false);
   assert.deepEqual(state.settings,index===0?initial.settings:{...initial.settings,provider:'yandex',yandex_folder_id:credentials.folder_id,yandex_model:credentials.model});
  }

  // An ordinary settings save with a blank key must preserve the saved key.
  await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/news/settings')&&r.request().method()==='PUT'),submit.click()]);
  await page.waitForFunction(()=>!document.querySelector('#news-settings button[type=submit]').disabled);
  const saved=await readState();
  assert.equal(saved.settings.length,750);
  assert.equal(saved.settings.provider,'yandex');assert.equal(saved.yandex_key_configured,true);
  assert.equal(attempts.length,2);assert.equal(aiTests,0);
  // Reusing the stored credential without testing must require confirmation.
  await model.fill('yandexgpt-5.1');
  const unchecked=page.getByRole('button',{name:'Сохранить без проверки',exact:true});
  page.once('dialog',d=>d.dismiss());
  await unchecked.click();
  assert.equal(attempts.length,2);
  page.once('dialog',d=>d.accept());
  await unchecked.click();
  await page.waitForFunction(()=>document.getElementById('news-yandex-result').textContent.includes('без проверки'));
  assert.deepEqual(attempts[2],{method:'POST',body:{folder_id:credentials.folder_id,model:'yandexgpt-5.1',check:false}});
  assert.equal((await readState()).settings.yandex_model,'yandexgpt-5.1');
  assert.equal(aiTests,0);
  await provider.selectOption('ollama');
  assert.equal(await secret.isVisible(),false);assert.equal(await page.locator('#news-field-model').isVisible(),true);
  await provider.selectOption('yandex');
  const remove=page.getByRole('button',{name:'Удалить ключ',exact:true});
  page.once('dialog',d=>d.dismiss());
  await remove.click();
  assert.equal((await readState()).yandex_key_configured,true);
  page.once('dialog',d=>d.accept());
  await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/news/yandex-key')&&r.request().method()==='DELETE'),remove.click()]);
  assert.equal((await readState()).yandex_key_configured,false);
  await page.request.put(base+'/api/news/settings',{headers,data:initial.settings,failOnStatusCode:true});
  assert.deepEqual(errors,[]);
  console.log('Yandex UI passed: mobile connection feedback, retry, draft retention, provider switch and confirmed deletion');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
