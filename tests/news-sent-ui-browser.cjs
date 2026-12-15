// Isolated server; sent-message reads/deletes are mocked.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];let confirmation='',deletes=0;
  page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>{confirmation=d.message();return d.accept();});
  const base=process.env.BASE_URL||'http://127.0.0.1:18089',key='browser-test-key-000000000000000000000';
  const state=await(await page.request.get(base+'/api/news',{headers:{Authorization:'Bearer '+key}})).json();
  state.destinations=[{chat_id:'123',name:'Тестовый канал',enabled:1,photos:0}];state.articles=[];state.queue=[];state.deliveries=[{article_id:1,chat_id:'123',status:'sent',mid:'42',created:1793500000}];
  await page.route('**/api/news',r=>r.fulfill({json:state}));
  await page.route('**/api/news/sent/1/123',r=>{if(r.request().method()==='DELETE'){deletes++;state.deliveries[0].delete_state='deleted';return r.fulfill({json:{deleted:true}});}return r.fulfill({json:{delivery:state.deliveries[0],message:{text:'Реальное сообщение из MAX',elements:[{type:'STRONG',from_:0,length:8}],attaches:[]},origin:'max',notice:'Сообщение загружено из MAX'}});});
  await page.goto(base);await page.locator('#key').fill(key);await page.locator('#unlock').click();await page.locator('#workspace').waitFor();await page.locator('#tab-news').click();await page.locator('[data-news-view=history]').click();
  await page.locator('#news-deliveries').getByRole('button',{name:'Посмотреть сообщение',exact:true}).click();await page.locator('#news-sent-preview .news-message-bubble').waitFor();assert.ok((await page.locator('#news-sent-preview').textContent()).includes('Реальное сообщение из MAX'));
  assert.equal(await page.locator('#news-sent-preview').evaluate(e=>e.open),true);
  assert.ok((await page.locator('#news-sent-preview').boundingBox()).width<=422);
  await page.keyboard.press('Escape');await page.locator('#news-sent-preview').waitFor({state:'hidden'});
  await page.setViewportSize({width:390,height:700});
  await page.locator('#news-deliveries').getByRole('button',{name:'Посмотреть сообщение',exact:true}).click();
  await page.locator('#news-sent-preview .news-message-bubble').waitFor();
  const bounds=await page.locator('#news-sent-preview').boundingBox();assert.ok(bounds.x>=0&&bounds.x+bounds.width<=390&&bounds.y>=0&&bounds.y+bounds.height<=700);
  await page.getByRole('button',{name:'Закрыть просмотр',exact:true}).click();
  await page.locator('#news-sent-preview').waitFor({state:'hidden'});
  await page.locator('#news-deliveries').getByRole('button',{name:'Удалить из чата',exact:true}).click();await page.waitForFunction(()=>document.getElementById('news-feedback').textContent.includes('подтвердил удаление'));
  assert.equal(deletes,1);assert.ok(confirmation.includes('Тестовый канал')&&confirmation.includes('42')&&confirmation.includes('у всех участников'));assert.ok((await page.locator('#news-deliveries').textContent()).includes('Удалено из MAX'));assert.equal(await page.locator('#news-deliveries').getByRole('button',{name:'Удалить из чата',exact:true}).count(),0);assert.deepEqual(errors,[]);
  console.log('Sent UI: actual message preview, deletion confirmation and retained history OK');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
