// Run from the project root with Playwright available on Node's module path.
const {chromium}=require('playwright');
const {spawn,spawnSync}=require('node:child_process');
const {mkdtempSync,readFileSync}=require('node:fs');
const {tmpdir}=require('node:os');
const path=require('node:path');
const crypto=require('node:crypto');
const root=path.resolve(__dirname,'..');
const data=mkdtempSync(path.join(tmpdir(),'folio-browser-'));
const python=process.env.TEST_PYTHON||'python';
const pw=crypto.randomBytes(24).toString('hex');
const port=process.env.FOLIO_TEST_PORT||'18042';
const base='http://127.0.0.1:'+port;
const env={...process.env,FOLIO_DATA:data,MAIL_MODE:'console',HTTPS:'0',PUBLIC_URL:base,PORT:port,BIND:'127.0.0.1',TEST_EDITOR_PASSWORD:pw,PYTHONDONTWRITEBYTECODE:'1'};
const fixture="import os,app;from core import db,run;from werkzeug.security import generate_password_hash;app.seed();ctx=app.app.app_context();ctx.push();run(\"INSERT INTO users(name,email,password,role,verified) VALUES('Editor','qa@example.org',?,'admin',1)\",(generate_password_hash(os.environ['TEST_EDITOR_PASSWORD']),));db().commit();ctx.pop()";
const setup=spawnSync(python,['-c',fixture],{cwd:root,env,encoding:'utf8'});
if(setup.status!==0)throw Error(setup.stderr||'Fixture failed');
const service=spawn(python,['-u','app.py','serve'],{cwd:root,env,stdio:['ignore','pipe','pipe']});
let log='';
service.stdout.on('data',x=>log+=x);
const delay=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 let browser;
 try{
  for(let i=0;i<100&&!log.includes('listening');i++)await delay(100);
  browser=await chromium.launch({channel:process.env.CHROME_CHANNEL||'chrome',headless:true});
  const page=await browser.newPage();
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/admin/login');
  await page.getByLabel('Email address').fill('qa@example.org');
  await page.getByLabel('Password',{exact:true}).fill(pw);
  await page.getByRole('button',{name:'Sign in',exact:true}).click();
  await page.getByRole('status').waitFor();
  const token=log.match(/\/auth\/mfa\/[A-Za-z0-9_-]+/);
  if(!token)throw Error('Local MFA message missing');
  await page.goto(base+token[0]);
  await page.getByRole('button',{name:'Sign in securely'}).click();
  await page.getByRole('heading',{name:'Dashboard',exact:true}).waitFor();
  await page.goto(base+'/admin/upload');
  const pdf=Buffer.concat([readFileSync(path.join(root,'seed','calculus.pdf')),Buffer.from('\n%browser-test')]);
  await page.locator('#pdfs').setInputFiles({name:'Browser upload.pdf',mimeType:'application/pdf',buffer:pdf});
  await page.getByLabel('Document title').fill('Browser upload');
  const categoryBox=page.locator('[data-upload-group="category"]');
  await categoryBox.locator('select').selectOption({label:'Add custom category…'});
  await categoryBox.getByLabel('New category name').fill('Career preparation');
  await categoryBox.getByRole('button',{name:'Add category',exact:true}).click();
  await categoryBox.getByRole('status').getByText('Career preparation selected.').waitFor();
  if(await categoryBox.locator('option:checked').textContent()!=='Career preparation')throw Error('Custom category not selected');
  await page.getByLabel('Publication status').selectOption('published');
  await page.getByRole('button',{name:'Save resource'}).click();
  await page.waitForURL('**/admin/content');
  await page.getByRole('link',{name:'Browser upload',exact:true}).waitFor();
  await page.close();
  for(const width of [1440,390]){
   const guest=await browser.newPage({viewport:{width,height:900}});
   guest.on('pageerror',e=>errors.push(e.message));
   for(const route of ['/','/browse','/categories','/resource/1','/reader/1','/login','/register','/contact']){
    const response=await guest.goto(base+route);
    if(response.status()!==200||await guest.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error('Layout or response failure '+width+' '+route);
   }
   await guest.goto(base);
   await guest.locator('[data-suggest]').fill('Browser upload');
   await guest.locator('.suggestions a').first().click();
   await guest.getByRole('link',{name:'Read online',exact:true}).click();
   await guest.getByRole('button',{name:'Next page',exact:true}).click();
   if(await guest.locator('#jump').inputValue()!=='2')throw Error('Reader navigation failed');
   await guest.locator('[data-op=text]').click();
   await guest.locator('#paper pre').waitFor();
   await guest.close();
  }
  if(errors.length)throw Error(errors.join('; '));
  console.log('PASS: administrator MFA, device upload, public discovery, mobile and desktop reader.');
 }finally{
  if(browser)await browser.close();
  service.kill();
  console.log('Isolated test data: '+data);
 }
})().catch(e=>{console.error(e);process.exitCode=1});

