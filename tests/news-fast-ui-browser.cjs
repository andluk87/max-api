// Use an empty test DATA_DIR. No model requests or posting.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const base=process.env.BASE_URL||'http://127.0.0.1:18089';
 assert.ok(['127.0.0.1','localhost','[::1]'].includes(new URL(base).hostname));
 const key='browser-test-key-000000000000000000000',headers={Authorization:'Bearer '+key};
 const browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.CHROMIUM_PATH});
 try{
  const page=await browser.newPage({viewport:{width:375,height:780}});
  const read=async()=> (await (await page.request.get(base+'/api/news',{headers})).json()).settings;
  const previous=await read();
  await page.goto(base);
  await page.locator('#key').fill(key);
  await page.locator('#unlock').click();
  await page.locator('#workspace').waitFor();
  await page.locator('#tab-news').click();
  await page.locator('[data-news-view=settings]').click();
  const fast=page.locator('#news-field-ollama_fast'), provider=page.locator('#news-field-provider');
  await fast.waitFor();
  assert.equal(await fast.isChecked(),false);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await fast.check();
  await provider.selectOption('yandex');
  assert.equal(await fast.isVisible(),false);
  assert.equal(await page.locator('#news-ollama-fast-hint').isVisible(),false);
  await provider.selectOption('ollama');
  assert.equal(await fast.isChecked(),true);
  const save=async()=>{
   await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/news/settings')&&r.request().method()==='PUT'),
    page.locator('#news-settings button[type=submit]').click()]);
   await page.waitForFunction(()=>!document.querySelector('#news-settings button[type=submit]').disabled);
  };
  await save();
  assert.deepEqual(await read(),{...previous,ollama_fast:true});
  await fast.uncheck();await save();
  assert.deepEqual(await read(),previous);
  console.log('Fast mode UI passed');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
