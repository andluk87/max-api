// Self-contained loopback fixture. The NDJSON response stays open until the UI
// renders its first token. No MAX account, external requests or model needed.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
const http=require('node:http');
const fs=require('node:fs');
const path=require('node:path');

(async()=>{
 const key='browser-test-key-000000000000000000000';
 const models=['qwen2.5:3b','qwen3:8b'];
 const question='Поясни <b>текст</b>',first='Привет, ',last='<i>Иван</i>!';
 let allowed=true,revision=7,messages=[],releaseToken,finish,stops=0,deletes=0;
 const prompts=[],errors=[];
 const server=http.createServer(async(req,res)=>{
  const url=new URL(req.url,'http://localhost').pathname;
  const json=data=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(data));};
  if(url==='/'||/^\/ui\/[\w.-]+\.(css|js)$/.test(url)){
   const file=url==='/'?'index.html':path.basename(url);
   res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':'text/html; charset=utf-8');
   return res.end(fs.readFileSync(path.join(__dirname,'../app/static',file)));
  }
  if(!url.startsWith('/api/'))return res.writeHead(404).end();
  if(req.headers.authorization!=='Bearer '+key)return res.writeHead(401).end();
  const uid=req.headers['x-user-id']||'admin';
  if(url==='/api/whoami')return json({role:'admin',user:{id:uid,name:uid},modules:{ai_chat:allowed,news:false}});
  if(url==='/api/status')return json({state:'disconnected'});
  if(url==='/api/favorite-chats')return json({chats:[]});
  if(url==='/api/saved-messages')return json({messages:[]});
  if(url==='/api/send-runs')return json({runs:[]});
  if(url==='/api/ai-chat/stop'&&req.method==='POST'){
   stops++;
   finish?.();
   return json({stopped:true,revision});
  }
  if(url!=='/api/ai-chat')return res.writeHead(404).end();
  if(req.method==='GET'){
   if(uid!=='admin')errors.push('Chat request while managing another account');
   return json({messages,model:prompts.at(-1)?.model||models[0],models,busy:!!finish,revision});
  }
  if(req.method==='DELETE'){
   deletes++;messages=[];revision++;
   return json({ok:true,revision});
  }
  if(req.method!=='POST')return res.writeHead(405).end();
  let body='';
  for await(const part of req)body+=part;
  const prompt=JSON.parse(body);
  prompts.push(prompt);
  const started=prompts.length===1;
  finish=()=>{
   finish=null;
   if(started){
    messages=[{role:'user',content:prompt.message,created:1700000000},{role:'assistant',content:first+last,created:1700000001}];
    revision++;
    res.write(JSON.stringify({delta:last})+'\n');
   }
   res.end(JSON.stringify({done:true,revision,truncated:false})+'\n');
  };
  res.writeHead(200,{'Content-Type':'application/x-ndjson'});
  const ready=started?new Promise(resolve=>{releaseToken=resolve;}):Promise.resolve();
  res.write(JSON.stringify({thinking:true})+'\n');
  await ready;
  // Split inside a UTF-8 character to exercise the streaming decoder.
  const line=Buffer.from(JSON.stringify({delta:started?first:'Прерываем'})+'\n');
  const split=line.indexOf('П')+1;
  res.write(line.subarray(0,split));
  setTimeout(()=>res.write(line.subarray(split)),30);
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 let browser;
 try{
  browser=await chromium.launch({headless:true,args:['--no-sandbox'],executablePath:process.env.CHROMIUM_PATH});
  const page=await browser.newPage({viewport:{width:390,height:844}});
  page.setDefaultTimeout(10000);
  page.on('pageerror',err=>errors.push(err.message));
  await page.goto('http://127.0.0.1:'+server.address().port);
  const tab=page.locator('#tab-ai-chat'),input=page.locator('#ai-chat-input');
  const send=page.locator('#ai-chat-send'),stop=page.locator('#ai-chat-stop'),clear=page.locator('#ai-chat-clear');
  const log=page.locator('#ai-chat-log'),model=page.locator('#ai-chat-model');
  const answer=log.locator('.ai-chat-message[data-role=assistant] .ai-chat-text');
  await page.locator('#key').fill(key);
  await page.locator('#unlock').click();
  await page.locator('#workspace').waitFor();
  await tab.click();
  await page.waitForFunction(()=>document.getElementById('ai-chat-model').options.length===2);
  assert.equal(await model.inputValue(),models[0]); // previous server without Turbo
  await model.selectOption(models[1]);
  await page.locator('#ai-chat-mode-note').waitFor();
  assert.equal(await send.isDisabled(),true);
  await input.fill(question);
  await send.click();
  await page.locator('#ai-chat-status').filter({hasText:'Обдумываю'}).waitFor();
  releaseToken();
  await answer.filter({hasText:first.trim()}).waitFor();
  assert.equal(await answer.textContent(),first);
  assert.deepEqual(prompts,[{model:models[1],message:question,revision:7}]);
  await stop.waitFor();
  finish();
  await answer.filter({hasText:last}).waitFor();
  await log.locator('.ai-chat-copy').waitFor();
  assert.equal(await log.locator('.ai-chat-latency').count(),0);
  assert.equal(await answer.evaluate(el=>el.childNodes.length),1);
  assert.equal(await answer.textContent(),first+last);
  assert.equal(await log.locator('.ai-chat-message[data-role=user] .ai-chat-text').textContent(),question);
  assert.equal(await log.locator('.ai-chat-text b,.ai-chat-text i').count(),0);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);

  await input.fill('Останови ответ');
  await send.click();
  await answer.filter({hasText:'Прерываем'}).waitFor();
  assert.equal(prompts[1].revision,8);
  await stop.click();
  await clear.click({trial:true});
  assert.equal(stops,1);
  assert.equal(await input.inputValue(),'Останови ответ');
  page.once('dialog',dialog=>dialog.dismiss());
  await clear.click();
  assert.equal(deletes,0);
  page.once('dialog',dialog=>dialog.accept());
  await clear.click();
  await page.locator('#ai-chat-empty').waitFor();
  assert.equal(deletes,1);
  assert.equal(await log.locator('.ai-chat-message').count(),0);

  await input.fill('Личный черновик');
  page.once('dialog',dialog=>dialog.accept());
  await page.evaluate(()=>manageAccount('reader','Тест'));
  await tab.waitFor({state:'hidden'});
  assert.equal(await input.inputValue(),'');
  const longText='**тест**'.repeat(5000);
  messages=[{role:'assistant',content:longText,created:1700000000},
    {role:'user',content:'**Мой текст**',created:1700000001},
    {role:'assistant',content:'Личная история\n```python\ndef hello():\n    return "<script>"\n```',created:1700000002}];
  page.once('dialog',dialog=>dialog.accept());
  await page.evaluate(()=>manageAccount('admin','Администратор'));
  await tab.click();
  await answer.filter({hasText:'Личная история'}).waitFor();
  const restored=answer.last();
  assert.equal(await restored.locator('.ai-code-label').textContent(),'Python');
  assert.equal(await restored.locator('.ai-token-keyword').first().textContent(),'def');
  assert.equal(await restored.locator('.ai-token-string').textContent(),'"<script>"');
  assert.equal(await restored.locator('script').count(),0);
  assert.equal(await log.locator('[data-role=user] .ai-chat-text').last().textContent(),'**Мой текст**');
  assert.equal(await log.locator('[data-role=user] strong').count(),0);
  assert.equal(await log.locator('.ai-chat-text').first().textContent(),longText);
  assert.equal(await log.locator('strong').count(),0);
  allowed=false;
  await page.evaluate(()=>refresh());
  await tab.waitFor({state:'hidden'});
  assert.equal(await page.locator('#panel-ai-chat').isVisible(),false);
  assert.equal((await log.textContent()).includes('Личная история'),false);
  assert.deepEqual(errors,[]);
  console.log('AI chat passed: streamed UTF-8, escaping, deep model, stop, clear, account isolation and revocation');
 }finally{
  if(browser)await browser.close();
  server.close();
  server.closeAllConnections();
 }
})().catch(err=>{console.error(err);process.exitCode=1;});
