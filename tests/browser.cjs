// Run from a development machine with Playwright and Chromium installed.
const assert = require('node:assert/strict');
const {spawn, spawnSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const net = require('node:net');
const {once} = require('node:events');
const {chromium} = require('playwright');

const root = path.resolve(__dirname, '..');
const python = process.env.JPJ_PYTHON || 'python';
const sizes = [[1920,1080], [1366,768], [960,720]];
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

async function availablePort() {
  const socket = net.createServer();
  socket.listen(0,'127.0.0.1');
  await once(socket,'listening');
  const {port} = socket.address();
  await new Promise(resolve => socket.close(resolve));
  return port;
}

async function login(page, url, role, risk=false) {
  await page.goto(url+'/login');
  if (role === 'student') {
    await page.locator('[name=email]').fill((risk?'risk':'ready')+'.student@jpj.local');
    await page.locator('[name=password]').fill('Student123!');
  } else {
    await page.locator('summary').click();
    await page.locator('[data-demo='+role+']').click();
  }
  await page.locator('#auth-form button').click();
  await page.waitForURL('**/overview');
}

async function checkLayout(page, label) {
  const problem = await page.evaluate(() => {
    if (document.documentElement.scrollWidth > innerWidth+1) return 'horizontal overflow';
    const blocks = [...document.querySelectorAll('.kpis,.analytics,.two-col,.session-grid')];
    for (const block of blocks) {
      const rects = [...block.children].filter(n=>n.getClientRects().length).map(n=>n.getBoundingClientRect());
      for (let i=0; i<rects.length; i++) for (const b of rects.slice(i+1)) {
        const a=rects[i];
        if (Math.min(a.right,b.right)-Math.max(a.left,b.left)>1 && Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1)
          return 'overlapping cards in '+block.className;
      }
    }
    return '';
  });
  assert.equal(problem,'',label+' '+problem);
}
async function checkDialog(page, locator) {
  await locator.waitFor({state:'visible'});
  const b=await locator.boundingBox(), size=page.viewportSize();
  assert.ok(b && b.x>=0 && b.y>=0 && b.x+b.width<=size.width+1 && b.y+b.height<=size.height+1, 'dialog exceeds viewport');
  await page.keyboard.press('Escape');
}
async function checkPage(page, pathname, role, width) {
  assert.equal(await page.locator('#notice.error:visible').count(),0,pathname+' shows an application error');
  if (pathname === '/overview' && width === 960) {
    const toggle=page.locator('#nav-toggle');
    assert.equal(await page.locator('.workspace-nav').isVisible(),false);
    await toggle.click();
    assert.equal(await page.locator('.workspace-nav').isVisible(),true);
    await page.keyboard.press('Escape');
    assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  }
  if (pathname === '/question-bank') {
    const bank=await (await page.request.get(new URL('/api/staff/questions',page.url()).href)).json();
    const sample=bank.questions[0];
    await page.locator('#question-search').fill(sample.explanation);
    await page.locator('#question-category').selectOption(sample.category);
    assert.equal(await page.locator('#question-count').textContent(),`Showing 1 of ${bank.questions.length} questions`);
    if (role==='admin') {
      await page.locator('[data-question-id]').click();
      assert.equal(await page.locator('[name=question_text]').inputValue(),sample.question_text);
      await page.locator('[name=question_text]').fill('Unsaved work');
    } else {
      assert.equal(await page.locator('[data-question]:visible summary').textContent(),sample.question_text);
    }
    await page.locator('#question-search').fill('a phrase absent from every question');
    assert.match(await page.locator('#question-count').textContent(),/^Showing 0 /);
    if(role==='admin') assert.equal(await page.locator('[name=question_text]').inputValue(),'Unsaved work');
  }
  if (pathname === '/history') {
    const cards=page.locator('.history-item');
    assert.ok(await cards.count()>0);
    await page.locator('#history-type').selectOption('supervised');
    await page.locator('#history-outcome').selectOption('pass');
    assert.ok(await page.locator('.history-item:visible').count()>0);
    assert.equal(await page.locator('.history-item:visible:not([data-outcome=pass][data-type=supervised])').count(),0);
    await page.locator('#history-type').selectOption('independent');
    await page.locator('#history-outcome').selectOption('fail');
    const independent=await page.locator('.history-item:visible').count();
    assert.equal(independent,role==='instructor'?0:1);
    assert.equal(await page.locator('[href="/api/export/sessions.csv"]').count(),role==='student'?0:1);
  }
  if (pathname==='/exam-bookings' && role!=='student') {
    await page.locator('[data-status-filter=pending]').click();
    assert.equal(await page.locator('.booking-entry:visible').count(),0);
    await page.locator('[data-status-filter=approved]').click();
    await page.locator('#booking-search').fill('READY');
    assert.equal(await page.locator('.booking-entry:visible').count(),1);
    await page.locator('#booking-search').fill('no such learner');
    assert.equal(await page.locator('.booking-entry:visible').count(),0);
    await page.locator('[data-status-filter=rejected]').click();
  }
  if (pathname==='/student-exam-details') assert.equal(await page.locator('[href="/api/export/learners.csv"]').count(),1);
  if (pathname==='/theory') {
    const progress=await (await page.request.get(new URL('/api/theory/progress',page.url()).href)).json();
    assert.equal(await page.locator('#progress p strong').textContent(),progress.probability.toFixed(1)+'%');
  }
  if (pathname==='/readiness-prediction') {
    await page.locator('#score-chart svg').waitFor();
    assert.equal(await page.evaluate(()=>percentLabel(17)),'17.0%');
    assert.equal(await page.evaluate(()=>percentLabel(0.17)),'0.2%');
    if (role==='student') {
      const ready=await (await page.request.get(new URL('/api/theory/progress',page.url()).href)).json();
      assert.ok((await page.locator('#breakdown').textContent()).endsWith(ready.probability.toFixed(1)+'%'));
    }
    if (role!=='student') {
      const risk=await page.locator('#student-select option').evaluateAll(opts=>opts.find(x=>x.text.includes('At-Risk Candidate')).value);
      await page.locator('#student-select').selectOption(risk);
      await page.waitForFunction(()=>document.querySelector('#readiness-score')?.textContent==='8.0');
      await page.locator('#why-locked').click();
      await checkDialog(page,page.locator('#gate-modal'));
    }
    await page.evaluate(()=>{
      for (const id of ['theory-chart','compliance-chart','score-chart','modal-improvements']) document.getElementById(id)?.remove();
      return showReadiness();
    });
  }
  if (pathname==='/blindspot-session') {
    await page.locator('#enable-audio').click();
    const hold=await page.evaluate(()=>{
      const sample={face:true,state:'checking',current_yaw:-42,yaw_base:0,hold_duration:.2,target_angle:40,hold_seconds:.4};
      telemetry(sample);
      const value=document.getElementById('hold-progress').value;
      for (const id of ['yaw-pointer','hold-progress','live-status','camera-box']) document.getElementById(id)?.remove();
      telemetry(sample);
      return value;
    });
    assert.equal(hold,.5);
  }
  if (pathname==='/admin') {
    await page.locator('[data-edit]').first().click();
    await checkDialog(page,page.locator('#edit-user-modal'));
  }
}
async function sweep(browser, origin, role) {
  const context=await browser.newContext();
  const errors=[], external=[];
  context.on('page',p=>{
    p.on('pageerror',e=>errors.push(e.message));
    p.on('console',msg=>{if(msg.type()==='error') errors.push(msg.text()+' on '+p.url());});
  });
  await context.route('**/*',route=>{
    const url=new URL(route.request().url());
    if (['http:','https:'].includes(url.protocol) && url.origin!==origin) {
      external.push(url.href); return route.abort();
    }
    return route.continue();
  });
  try {
    const page=await context.newPage();
    page.setDefaultTimeout(9000);
    await login(page,origin,role);
    const workspace=await page.locator('.workspace-nav a').evaluateAll(links=>links.map(a=>a.pathname));
    const sessions=await (await page.request.get(origin+'/api/sessions')).json();
    const bookings=await (await page.request.get(origin+'/api/bookings')).json();
    const report='/report/'+sessions[0].id, receipt='/booking-receipt/'+bookings[0].id;
    const routes=['/login','/register','/',...workspace,report,receipt,'/docs','/redoc'];
    if(role!=='student') routes.push('/assessment');
    let checks=0;
    for (const [width,height] of sizes) {
      await page.setViewportSize({width,height});
      for(const pathname of routes) {
        const response=await page.goto(origin+pathname,{waitUntil:'networkidle'});
        assert.equal(response.status(),200,role+' '+pathname);
        if (workspace.includes(pathname)) await page.locator('.workspace-nav [aria-current=page]').waitFor({state:'attached'});
        if (pathname==='/docs') await page.locator('.swagger-ui .opblock').first().waitFor();
        if (pathname==='/redoc') await page.getByRole('heading',{name:/JPJ Blind-Spot Training/}).first().waitFor();
        if (pathname===report) assert.match(await page.locator('main').innerText(),/MYT/);
        if (pathname===receipt) assert.match(await page.locator('body').innerText(),/JPJ-MOCK-/);
        if (pathname==='/register') {
          await page.locator('#auth-form button').click();
          assert.match(await page.locator('#error-email').textContent(),/required/);
          await page.locator('[name=password]').fill('weak');
          await page.locator('#auth-form button').click();
          assert.match(await page.locator('#error-password').textContent(),/12 characters/);
        }
        await checkLayout(page,role+' '+width+' '+pathname);
        await checkPage(page,pathname,role,width);
        checks++;
      }
    }
    assert.deepEqual(external,[],role+' external assets');
    assert.deepEqual(errors,[],role+' browser errors');
    console.log(role+': '+checks+' page/viewport checks passed');
    return checks;
  } finally {await context.close();}
}

async function verifyRegistration(browser, origin) {
  const staff = await browser.newContext(), publicUser = await browser.newContext();
  const errors=[];
  try {
    for (const context of [staff,publicUser]) context.on('page',p=>{
      p.on('pageerror',e=>errors.push(e.message));
      p.on('console',msg=>{if(msg.type()==='error') errors.push(msg.text());});
    });
    const roster = await staff.newPage(), form = await publicUser.newPage();
    await login(roster,origin,'instructor');
    await roster.goto(origin+'/instructor/rookies');
    await roster.locator('#roster-list .list-row').first().waitFor();
    await form.goto(origin+'/register');
    await form.locator('[name=name]').fill('New Browser Learner');
    await form.locator('[name=email]').fill('new.browser@school.test');
    await form.locator('[name=license_class]').selectOption('D');
    await form.locator('[name=password]').fill('ValidPassword123!');
    await form.locator('#auth-form button').click();
    await form.waitForURL('**/login');
    const newRow=roster.locator('#rookie-list .list-row').filter({hasText:'New Browser Learner'});
    await newRow.waitFor({timeout:7000});
    assert.match(await newRow.innerText(),/Class D\b/);
    assert.deepEqual(errors,[]);
    console.log('Registration without an ID appeared on the already-open instructor roster.');
  } finally { await staff.close(); await publicUser.close(); }
}

async function main() {
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'jpj-browser-'));
  const origin='http://127.0.0.1:'+await availablePort();
  const env={...process.env, DATABASE_URL:'sqlite:///'+path.join(directory,'test.db').replaceAll('\\','/'),
    SESSION_SECRET:'browser-verification-only', JPJ_DEMO_ACCOUNTS:'1', MPLCONFIGDIR:directory};
  let server, browser;
  try {
    const seed=spawnSync(python,['manage.py','seed-showcase'],{cwd:root,env,encoding:'utf8'});
    assert.equal(seed.status,0,seed.stderr || seed.error?.message);
    server=spawn(python,['-m','uvicorn','main:app','--host','127.0.0.1','--port',new URL(origin).port],{cwd:root,env,stdio:'ignore'});
    let ready=false;
    for(let i=0;i<120 && !ready;i++) {
      try {ready=(await fetch(origin+'/login')).ok;} catch {await delay(250);}
      if(server.exitCode!==null) throw Error('Verification server exited during startup');
    }
    assert.ok(ready,'Verification server timed out');
    browser=await chromium.launch({executablePath:process.env.JPJ_CHROMIUM || undefined});
    const results=await Promise.allSettled(['student','instructor','admin'].map(role=>sweep(browser,origin,role)));
    for(const result of results) if(result.status==='rejected') throw result.reason;
    await verifyRegistration(browser,origin);
    console.log(results.reduce((sum,result)=>sum+result.value,0)+' total. Zero console errors, page exceptions or external asset requests.');
  } finally {
    if(browser) await browser.close();
    if(server && server.exitCode===null){const closed=once(server,'exit');server.kill();await closed;}
    fs.rmSync(directory,{recursive:true,force:true});
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
