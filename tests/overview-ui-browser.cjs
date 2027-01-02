// Disposable local MAX API. Only the administrator's chart data is simulated.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');

(async()=>{
  const base=new URL(process.env.BASE_URL||'http://127.0.0.1:18089');
  assert.ok(['127.0.0.1','localhost','[::1]'].includes(base.hostname));
  const key=process.env.TEST_API_KEY||'browser-test-key-000000000000000000000';
  const headers={Authorization:'Bearer '+key}, users=base.origin+'/api/admin/users';
  const browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.CHROMIUM_PATH});
  const page=await browser.newPage({viewport:{width:1366,height:840}}),errors=[],requests=[];
  const locate=selector=>page.locator(selector),saved=locate('[data-metric=saved]');
  const curves=locate('#trend-chart path[data-series]'),search=locate('#find-text');
  let userId,failOnce=true;
  try{
    page.on('pageerror',error=>errors.push(error.message));
    await page.route('**/api/overview?*',route=>{
      const req=route.request(),days=Number(new URL(req.url()).searchParams.get('days'));
      const uid=req.headers()['x-user-id'];
      requests.push([days,uid]);
      if(uid)return route.continue();
      if(days===30 && failOnce){failOnce=false;return route.fulfill({status:503,json:{detail:'Test'}});}
      const series=Array.from({length:days},(_,i)=>({
        date:'2026-06-'+String(i+1).padStart(2,'0'),incoming:i+1,delivered:1,forwarded:2
      }));
      return route.fulfill({json:{series,counts:{saved:42,favorites:3,relays:2,pending:1},
        totals:{incoming:days*(days+1)/2,delivered:days,forwarded:days*2}}});
    });
    await page.goto(base.origin);
    await locate('#key').fill(key);
    await locate('#unlock').click();
    await curves.first().waitFor();
    assert.equal(await saved.textContent(),'42');
    assert.equal(await curves.count(),3);
    await locate('[data-plot=incoming]').click();
    assert.equal(await locate('#trend-chart path[data-series=incoming]').count(),0);
    await locate('[data-plot=delivered]').click();
    await locate('[data-plot=forwarded]').click();
    assert.equal(await curves.getAttribute('data-series'),'forwarded','keep the last series visible');
    await locate('#overview-period').selectOption('30');
    await locate('#retry-stats').waitFor();
    assert.equal(await saved.textContent(),'—');
    assert.equal(await curves.count(),0);
    await locate('#retry-stats').click();
    await locate('[data-plot=forwarded] b').filter({hasText:'60'}).waitFor();
    assert.deepEqual(requests,[[7,undefined],[30,undefined],[30,undefined]]);
    await locate('#trend-chart').press('Home');
    assert.match(await locate('#plot-tip strong').textContent(),/^1\s/);
    await locate('#trend-chart').press('End');
    assert.match(await locate('#plot-tip strong').textContent(),/^30\s/);

    await page.keyboard.press('Control+k');
    await search.fill('  РАСПИСАНИЕ  ');
    assert.equal(await locate('#find-items button').count(),1);
    await search.press('ArrowDown');
    await page.keyboard.press('Enter');
    await locate('#panel-saved').waitFor();
    assert.ok(await locate('#finder').isHidden());
    assert.equal(await saved.textContent(),'—');

    const name='Overview '+Date.now();
    const account=await page.request.post(users,{headers,data:{name}});
    assert.equal(account.ok(),true);
    userId=(await account.json()).user.id;
    await locate('#toggle-rail').click();
    assert.equal(await locate('#toggle-rail').getAttribute('aria-expanded'),'false');
    await page.setViewportSize({width:375,height:720});
    await locate('#more-tabs').click();
    await search.fill('пользователи');
    await search.press('Enter');
    await locate('#panel-admin').waitFor();
    page.once('dialog',d=>d.accept());
    await locate('#adminusers .incomingcard').filter({hasText:name}).getByRole('button',{name:'Открыть панель'}).click();
    await saved.filter({hasText:'0'}).waitFor();
    assert.deepEqual(requests.at(-1),[30,userId]);
    assert.ok(await locate('#mobile-account').isVisible());
    assert.equal(await locate('#mobile-account').textContent(),name);
    assert.equal(await curves.count(),0);
    assert.equal(await locate('#plot-tip').textContent(),'');
    await page.keyboard.press('Control+k');
    await search.fill('ollama');
    assert.equal(await locate('#find-items button').count(),0,'hidden AI module stays out of search');
    await search.press('Escape');
    await locate('#finder').waitFor({state:'hidden'});
    assert.deepEqual(errors,[]);
    console.log('Overview: period, legend, retry, keyboard navigation, search and account isolation passed');
  }finally{
    try{if(userId)await page.request.delete(users+'/'+userId,{headers});}
    finally{await browser.close();}
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
