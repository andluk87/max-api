// Fresh local server and disposable data only. No MAX sign-in or model requests.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');

(async()=>{
  const base=new URL(process.env.BASE_URL||'http://127.0.0.1:18089');
  assert.ok(['127.0.0.1','localhost','[::1]'].includes(base.hostname));
  const browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.CHROMIUM_PATH});
  try{
    const page=await browser.newPage({viewport:{width:375,height:667},colorScheme:'light'});
    const errors=[],byId=id=>page.locator('#'+id);
    page.on('pageerror',error=>errors.push(error.message));
    await page.goto(base.origin);
    await byId('help-key').click();
    await byId('key-guide').waitFor();
    await byId('help-key').click();
    await byId('key-guide').waitFor({state:'hidden'});
    await byId('login-theme').click();
    assert.equal(await page.locator('html').getAttribute('data-bs-theme'),'dark');
    await byId('key').fill('invalid-test-key');
    await byId('reveal-key').click();
    assert.equal(await byId('key').getAttribute('type'),'text');
    await byId('unlock').click();
    await byId('loginerror').waitFor();
    assert.equal(await byId('key').getAttribute('type'),'password');
    assert.equal(await byId('key').inputValue(),'');

    await byId('key').fill(process.env.TEST_API_KEY||'browser-test-key-000000000000000000000');
    await byId('key').press('Enter');
    await byId('workspace').waitFor();
    await byId('appearance-toggle').click();
    await byId('ui-palette').selectOption('forest');
    await byId('ui-mode').selectOption('light');
    assert.equal(await page.locator('html').getAttribute('data-palette'),'forest');
    assert.equal(await page.locator('html').getAttribute('data-bs-theme'),'light');
    const box=await byId('appearance-menu').boundingBox();
    assert.ok(box.x>=0 && box.x+box.width<=375 && box.y+box.height<=667);
    await page.keyboard.press('Escape');
    await byId('appearance-menu').waitFor({state:'hidden'});
    assert.equal(await page.evaluate(()=>document.activeElement.id),'appearance-toggle');

    await page.locator('[data-open=editor]').click();
    await byId('panel-editor').waitFor();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
    await page.setViewportSize({width:1366,height:800});
    await byId('tab-connect').click();
    await page.locator('[data-open=relays]').click();
    await byId('panel-relays').waitFor();
    await byId('tab-admin').click();
    await byId('chat-links-jump').click();
    assert.equal(await page.evaluate(()=>document.activeElement.id),'chat-link-name');
    await byId('chat-link-name').waitFor();
    assert.deepEqual(errors,[]);
    console.log('Appearance UI: sign-in, masked key, themes, mobile menu, quick actions and chat-link focus passed');
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
