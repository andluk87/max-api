// Isolated local server only. Creates and removes a single test user, no MAX login.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');

(async()=>{
  const base=(process.env.BASE_URL || 'http://127.0.0.1:18105').replace(/\/$/,'');
  assert.ok(['127.0.0.1','localhost','[::1]'].includes(new URL(base).hostname));
  const key=process.env.TEST_API_KEY || 'browser-test-key-000000000000000000000';
  const headers={Authorization:'Bearer '+key};
  const browser=await chromium.launch({headless:true,args:['--no-sandbox'],
    ...(process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{})});
  const page=await browser.newPage(),name='Key rotation '+Date.now();
  const errors=[];
  const login=async (tab,credential)=>{
    tab.on('pageerror',()=>errors.push('pageerror'));
    await tab.goto(base);
    await tab.locator('#key').fill(credential);
    await tab.locator('#unlock').click();
    await tab.locator('#workspace').waitFor();
  };
  const who=credential=>page.request.get(base+'/api/whoami',{headers:{Authorization:'Bearer '+credential}});
  const dialog=page.locator('dialog#newkeybox[open]'),field=page.locator('#newuserkey');
  const card=page.locator('#adminusers .incomingcard').filter({hasText:name});
  const rotate=async()=>{
    await card.getByRole('button',{name:'Заменить ключ',exact:true}).click();
    await dialog.locator('#rotateuserkey').waitFor();
    assert.ok(!(await field.inputValue()),'Previous key was left in the dialog');
  };
  const dismiss=async()=>{
    await dialog.locator('#hideuserkey').click();
    await dialog.waitFor({state:'hidden'});
    assert.ok(!(await field.inputValue()),'Key was retained after closing');
  };
  let userURL;
  try{
    const status=await page.request.get(base+'/api/status',{headers});
    assert.equal((await status.json()).state,'disconnected','Use an isolated server');
    // Keep generated credentials out of the system clipboard.
    await page.addInitScript(()=>Object.defineProperty(navigator,'clipboard',{value:{
      writeText:async text=>{window.copiedCurrentKey=!!text && text===document.querySelector('#newuserkey').value;}
    }}));
    await login(page,key);
    await page.locator('#tab-admin').click();
    await page.locator('#adminname').fill(name);
    const created=page.waitForResponse(r=>r.url()===base+'/api/admin/users' && r.request().method()==='POST');
    await page.locator('#admincreate [type=submit]').click();
    const data=await (await created).json();
    userURL=base+'/api/admin/users/'+data.user.id;
    await dialog.locator('#copyuserkey').waitFor();
    const oldKey=await field.inputValue();
    assert.ok(oldKey && oldKey===data.api_key && await field.evaluate(el=>el.readOnly));
    await dismiss();

    await rotate();
    await dismiss();
    assert.equal((await who(oldKey)).status(),200);
    await page.setViewportSize({width:375,height:667});
    await rotate();
    await page.route(userURL+'/key',route=>route.fulfill({status:503,json:{detail:'Повторите позже'}}),{times:1});
    await dialog.locator('#rotateuserkey').click();
    await dialog.locator('#keystatus').filter({hasText:'Повторите позже'}).waitFor();
    assert.equal((await who(oldKey)).status(),200);
    let rotations=0;
    page.on('request',req=>{if(req.url()===userURL+'/key')rotations++;});
    await dialog.locator('#rotateuserkey').evaluate(button=>{button.click();button.click();});
    await dialog.locator('#copyuserkey').waitFor();
    assert.equal(rotations,1);
    assert.ok(await field.evaluate(el=>el.getBoundingClientRect().top>=0 && el.getBoundingClientRect().bottom<=innerHeight));
    const newKey=await field.inputValue();
    assert.ok(newKey && newKey!==oldKey && await field.evaluate(el=>el.readOnly));
    await dialog.locator('#copyuserkey').click();
    await page.waitForFunction(()=>window.copiedCurrentKey);
    await dismiss();
    assert.equal((await who(oldKey)).status(),401);
    const user=await browser.newPage();
    await login(user,'  Bearer '+newKey+'  ');
    assert.ok((await user.locator('#accountlabel').textContent()).includes(name));
    assert.ok(await user.locator('#tab-admin').isHidden());
    await user.close();

    await card.getByRole('button',{name:'Заблокировать',exact:true}).click();
    await card.getByRole('button',{name:'Разблокировать',exact:true}).waitFor();
    await rotate();
    await dialog.locator('#keyblocked').waitFor();
    await dismiss();
    assert.equal((await who(newKey)).status(),401);
    assert.deepEqual(errors,[]);
    console.log('Admin key creation, cancellation, replacement, copy, login and blocked warning passed');
  }finally{
    try{if(userURL)await page.request.delete(userURL,{headers});}
    finally{await browser.close();}
  }
})().catch(e=>{console.error(e.name,e.stack?.split('\n').filter(line=>line.includes('admin-key-ui-browser.cjs')).join('\n'));process.exitCode=1;});
