// Isolated server only; queue requests are mocked, no real MAX messages.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
  const base=process.env.BASE_URL||'http://127.0.0.1:18089',key='browser-test-key-000000000000000000000';
  const state=await(await page.request.get(base+'/api/news',{headers:{Authorization:'Bearer '+key}})).json();
  state.settings.enabled=true;state.settings.photos_allowed=true;state.articles=[];state.deliveries=[];
  state.destinations=[{chat_id:'123',name:'Тест без фото',enabled:1,photos:0},{chat_id:'124',name:'Другой канал',enabled:1,photos:1}];
  state.queue=[{article_id:1,chat_id:'123',title:'Полный пост',recipient:'Тест без фото',status:'queued',created:1793500000},{article_id:1,chat_id:'124',title:'Полный пост',recipient:'Другой канал',status:'queued',created:1793500000}];
  const post={id:1,url:'https://example.org/a.html',status:'queued',created:1793500000,data:{ai_title:'Полный пост',summary:'Полный текст сообщения из очереди.',image:'https://example.org/image.jpg',photo_author:'Автор',source:'МК на Чукотке'},deliveries:state.queue.map(q=>({...q}))};
  await page.route('**/api/news',r=>r.fulfill({json:state}));await page.route('**/api/news/article/1',r=>r.fulfill({json:post}));
  await page.route('**/api/news/queue/clear',r=>{const body=r.request().postDataJSON();const old=state.queue.length;state.queue=state.queue.filter(q=>body.chat_id&&q.chat_id!==body.chat_id);post.deliveries=post.deliveries.map(d=>({...d,status:state.queue.some(q=>q.chat_id===d.chat_id)?'queued':'cancelled'}));return r.fulfill({json:{cancelled:old-state.queue.length}});});
  await page.goto(base);await page.locator('#key').fill(key);await page.locator('#unlock').click();await page.locator('#workspace').waitFor();await page.locator('#tab-news').click();await page.locator('[data-news-view=queue]').click();await page.locator('.news-queue-item').first().waitFor();assert.equal(await page.locator('.news-queue-item').count(),2);
  await page.locator('.news-queue-item').first().getByRole('button',{name:'Посмотреть сообщение',exact:true}).click();await page.locator('.news-preview').waitFor();assert.equal(await page.locator('.news-preview-text').textContent(),'Полный текст сообщения из очереди.');assert.equal(await page.locator('.news-preview img').count(),0);assert.equal(await page.locator('.news-photo-credit').count(),0);
  await page.locator('[data-news-view=queue]').click();await page.locator('.news-queue-item').first().getByRole('button',{name:'Убрать из очереди',exact:true}).click();await page.waitForFunction(()=>document.querySelectorAll('.news-queue-item').length===1);
  await page.locator('#news-queue-clear').click();await page.waitForFunction(()=>document.getElementById('news-feedback').textContent.includes('Очередь очищена'));assert.equal(await page.locator('.news-queue-item').count(),0);assert.equal(await page.locator('#news-queue-clear').isDisabled(),true);assert.deepEqual(errors,[]);
  console.log('Queue management UI: full recipient preview, single cancellation and clear queue OK');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
