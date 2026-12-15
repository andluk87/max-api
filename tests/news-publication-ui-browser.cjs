// Isolated server. API responses below are fixtures; no real messages are sent.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));page.on('dialog',dialog=>dialog.accept());
  const base=process.env.BASE_URL||'http://127.0.0.1:18089',key='browser-test-key-000000000000000000000';
  const state=await(await page.request.get(base+'/api/news',{headers:{Authorization:'Bearer '+key}})).json();
  state.settings.enabled=true;state.settings.automatic=false;state.settings.photos_allowed=true;
  state.publication={automatic:false,worker_running:true,reasons:['Выбран режим ручного подтверждения'],manual_drafts:1};
  state.destinations=[{chat_id:'123',name:'Тест',enabled:1,photos:1}];state.deliveries=[];
  state.articles=[{id:1,url:'https://example.org/a.html',status:'draft',created:1793500000,publication_note:'Ручная копия: требуется подтверждение',data:{title:'Новость',ai_title:'Заголовок',summary:'Пересказ',manual_only:true,image:'',photo_author:'Не выводить',source:'МК на Чукотке',hashtags:['#Россия']}}];
  await page.route('**/api/news',r=>r.fulfill({json:state}));
  await page.route('**/api/news/article/1/allow-auto',r=>{state.articles[0].data.manual_only=false;state.articles[0].publication_note='Ожидает ручного подтверждения: автоматическая публикация выключена';state.publication.manual_drafts=0;return r.fulfill({json:{ok:true}});});
  await page.goto(base);await page.locator('#key').fill(key);await page.locator('#unlock').click();await page.locator('#workspace').waitFor();await page.locator('#tab-news').click();await page.locator('.news-preview').waitFor();
  assert.ok((await page.locator('#news-publication-status').textContent()).includes('Выбран режим ручного подтверждения'));
  assert.equal(await page.locator('.news-preview img').count(),0);assert.equal(await page.locator('.news-photo-credit').count(),0);
  for(const [label,url] of [['MAX','https://max.ru/channel_mkchukotka'],['ТГ','https://t.me/mkchukotka'],['ВК','https://vk.ru/mkchukotka']])assert.equal(await page.locator('.news-preview-socials').getByRole('link',{name:label,exact:true}).getAttribute('href'),url);
  assert.equal(await page.locator('.news-preview-feedback').getAttribute('href'),'https://max.ru/id540134012007_bot?start=9jBHQHHgwShBCw');
  const order=await page.locator('.news-preview').evaluate(n=>{const children=[...n.children];return children.indexOf(n.querySelector('.news-preview-socials'))<children.indexOf(n.querySelector('.news-preview-tags'))&&children.indexOf(n.querySelector('.news-preview-tags'))<children.indexOf(n.querySelector('.news-preview-feedback'));});assert.equal(order,true);
  await page.getByRole('button',{name:'Разрешить автопубликацию',exact:true}).click();await page.waitForFunction(()=>document.getElementById('news-feedback').textContent.includes('Включите автоматический режим'));
  assert.equal(await page.getByRole('button',{name:'Разрешить автопубликацию',exact:true}).count(),0);
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);assert.deepEqual(errors,[]);
  console.log('Publication UI: blocking reason, explicit manual-copy permission, no-photo preview and footer links OK');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
