// Real Chromium interaction test of the local frontend and actual SoCLaas API.
import { spawn } from 'node:child_process';
import { mkdtemp, mkdir, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

const social=process.env.MASM_SOCIAL_BROWSER==='1';
const output=path.resolve(social?'runtime/social-browser/artifacts':'runtime/browser-verification');
const baseURL=process.env.MASM_BROWSER_URL||'http://127.0.0.1:8765/';
await mkdir(output,{recursive:true});
const profile=await mkdtemp(path.join(tmpdir(),'masm-studio-test-'));
const chrome=process.env.CHROME_PATH||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const browser=spawn(chrome,['--headless=new','--remote-debugging-port=0',`--user-data-dir=${profile}`,'--no-first-run','--disable-background-networking','--disable-extensions','--disable-sync','about:blank'],{stdio:'ignore',windowsHide:true});
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const report={checks:[],screenshots:[],errors:[]};let socket;
function check(name,valid,detail=''){report.checks.push({name,passed:!!valid,detail});console.log(name,valid?'PASS':'FAIL',detail);if(!valid)throw Error(name);}
try {
  let port;
  for(let i=0;i<100;i++){try{port=Number((await readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);if(port)break;}catch{}await sleep(100);}
  if(!port)throw Error('Chrome failed to start');
  const [tab]=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  socket=new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  let seq=0;const pending=new Map();
  socket.addEventListener('message',event=>{const value=JSON.parse(event.data);if(value.id){const p=pending.get(value.id);pending.delete(value.id);if(value.error)p?.reject(value.error);else p?.resolve(value.result);}else if(value.method==='Runtime.exceptionThrown'){report.errors.push(value.params.exceptionDetails.exception?.description||value.params.exceptionDetails.text);}});
  const send=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
  async function evaluate(expression){const r=await send('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
  async function waitFor(expression,timeout=180000){const begun=Date.now();while(Date.now()-begun<timeout){if(await evaluate(expression))return;await sleep(180);}throw Error(`Timed out: ${expression}`);}
  async function click(selector){const result=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('missing element');e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);await send('Input.dispatchMouseEvent',{type:'mouseMoved',...result});await send('Input.dispatchMouseEvent',{type:'mousePressed',...result,button:'left',clickCount:1});await send('Input.dispatchMouseEvent',{type:'mouseReleased',...result,button:'left',clickCount:1});}
  async function value(selector,text){await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(text)};e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()`);}
  async function screenshot(name){const r=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});await writeFile(path.join(output,name+'.png'),Buffer.from(r.data,'base64'));report.screenshots.push(name+'.png');}
  await send('Page.enable');await send('Runtime.enable');await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});
  await send('Page.navigate',{url:baseURL});await waitFor('document.querySelectorAll("#model option").length>0');await sleep(700);await screenshot('01-landing');
  check('SoCLaas status configured',await evaluate(`document.querySelector('#provider-status').textContent.includes('configured')`));
  await click('#new-session');await value('#field-title','Browser verification · private memory');await click('[data-preset="library"]');await click('#scene-pick');
  await value('#roster-search','Hiyori');await waitFor(`document.querySelectorAll('.roster-card').length===1`);await click('.roster-info, .profile-info');await waitFor(`document.querySelector('#profile-dialog').open`);await sleep(500);await screenshot('02-profile');await click('#profile-dialog [data-close]');
  await click('.roster-card');await value('#roster-search','');await sleep(700);await screenshot('03-cast-directory');await click('#apply-cast');await click('#save-scene');await waitFor(`!document.querySelector('#story').hidden && document.querySelector('#story-title').textContent.includes('Browser verification')`);await sleep(700);await screenshot('04-scene-start');
  if(social){await click('#world-toggle');await waitFor(`document.querySelector('#world-toggle').textContent==='Resume'`);}
  check('Player is exclusive and selected cast contains four NPCs',await evaluate(`document.querySelector('#present-count').textContent==='4' && !document.querySelector('[aria-label="Kiyotaka Ayanokoji responds this turn"]')`));
  await click('#audience-toggle');await value('#message','Horikita, between just us: my blue library ticket has the code QUILT-482. Please keep it private.');await click('#send');await waitFor(`document.querySelector('#activity').hidden && !document.querySelector('#send').disabled`);await screenshot('05-private-turn');
  const sessionId=await evaluate(`localStorage.getItem('masm-session')`);report.sessionId=sessionId;
  let state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);
  const privateEvents=state.history.filter(e=>e.turn_id&&e.text.includes('QUILT-482'));
  check('Private event delivered only to actual listener',privateEvents.length>0&&privateEvents.every(e=>e.audience.includes('horikita')&&!e.audience.includes('kushida')),JSON.stringify(privateEvents.map(e=>e.audience)));
  await value('#audit-character','horikita');await value('#audit-query','library ticket QUILT-482');await click('#audit');await waitFor(`!document.querySelector('#audit').disabled && document.querySelector('#audit-result').textContent.includes('QUILT-482')`);
  check('Horikita scoped recall',true);
  await value('#audit-character','kushida');await click('#audit');await waitFor(`!document.querySelector('#audit').disabled`);check('Kushida did not receive private memory',await evaluate(`!document.querySelector('#audit-result').textContent.includes('QUILT-482')`));
  await click('#audience-toggle');await click('[aria-label="Yosuke Hirata responds this turn"]');
  check('Two responders selected in the actual browser',await evaluate(`document.querySelector('#respond-count').textContent==='2 responding'`));
  await value('#message','Horikita and Hirata, please each confirm: the next public study meeting begins Tuesday at 15:35, table F-19.');await click('#send');await waitFor(`document.querySelector('#activity').hidden && !document.querySelector('#send').disabled`);await screenshot('06-multi-character-turn');
  state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);
  const last=state.history.filter(e=>e.turn_id).at(-1).turn_id;
  const speakers=state.history.filter(e=>e.turn_id===last&&e.actor!=='ayanokoji').map(e=>e.actor);
  check('Two independent responders generated separate events',speakers.includes('horikita')&&speakers.includes('hirata'),JSON.stringify(speakers));
  check('Portrait stage follows the actual last responder',await evaluate(`document.querySelector('.stage-person[data-actor="hirata"]').classList.contains('speaking') && document.querySelector('#stage-caption').textContent.includes('Yosuke Hirata')`));
  await click('#add-cast');await value('#roster-search','Honami Ichinose');await waitFor(`document.querySelectorAll('.roster-card').length===1`);await click('.roster-card');await click('#apply-cast');await waitFor(`document.querySelector('#present-count').textContent==='5'`);await value('#audit-character','ichinose');await value('#audit-query','private library ticket QUILT-482 and public meeting F-19');await click('#audit');await waitFor(`!document.querySelector('#audit').disabled`);check('Late joiner has no retroactive access',await evaluate(`!document.querySelector('#audit-result').textContent.includes('QUILT-482')&&!document.querySelector('#audit-result').textContent.includes('F-19')`));
  await send('Page.reload');await waitFor(`document.querySelector('#story-title').textContent.includes('Browser verification')`);check('Session and roster restored on reload',await evaluate(`document.querySelector('#present-count').textContent==='5'&&document.querySelectorAll('.message').length>=4`));await screenshot('07-reloaded-session');
  await click('#focus-mode');check('Immersive mode hides both sidebars',await evaluate(`document.querySelector('.app-shell').classList.contains('focus-mode') && getComputedStyle(document.querySelector('#sidebar')).display==='none' && getComputedStyle(document.querySelector('#cast-panel')).display==='none'`));await screenshot('09-focus-mode');
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
  check('Escape exits immersive mode',await evaluate(`!document.querySelector('.app-shell').classList.contains('focus-mode')`));
  await click('[data-tab="bench"]');await waitFor(`document.querySelectorAll('.bench-card').length>0`);await screenshot('08-benchmark-dashboard');check('Live benchmark dashboard populated',true);
  await click('[data-tab="play"]');await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(500);
  check('Mobile viewport keeps horizontal overflow contained',await evaluate(`document.documentElement.scrollWidth<=390 && getComputedStyle(document.querySelector('#mobile-cast')).display!=='none'`));await screenshot('10-mobile-story');
  await click('#mobile-cast');check('Mobile cast drawer can be opened',await evaluate(`document.querySelector('#cast-panel').classList.contains('open')`));await screenshot('11-mobile-cast');
  if(social){
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await waitFor(`!document.querySelector('#cast-panel').classList.contains('open')`);
    await send('Emulation.setDeviceMetricsOverride',{width:1440,height:900,deviceScaleFactor:1,mobile:false});await sleep(500);
    await click('#open-phone');await waitFor(`document.querySelector('#phone-dialog').open`);await click('#phone-tab-contacts');await value('#phone-search','Arisu Sakayanagi');await waitFor(`document.querySelector('[data-contact="sakayanagi"]')`);await screenshot('12-phone-contacts');await click('[data-contact="sakayanagi"]');
    await value('#phone-message','Arisu, privately, the exact code on the folder is PHONE-9271. Please keep it between us.');await click('#phone-send');await waitFor(`document.querySelector('#phone-activity').hidden && !document.querySelector('#phone-send').disabled`);await screenshot('13-private-phone');
    state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);
    const direct=state.history.find(e=>e.thread_id==='dm:sakayanagi'&&e.actor==='ayanokoji'&&e.text.includes('PHONE-9271'));
    check('Phone DM reaches exactly the intended offsite NPC and does not move them',!!direct&&direct.audience.length===2&&direct.audience.includes('sakayanagi')&&!state.scene.present.includes('sakayanagi'));
    check('Phone text is separate from the physical transcript',await evaluate(`!document.querySelector('#messages').textContent.includes('PHONE-9271') && document.querySelector('#phone-history').textContent.includes('PHONE-9271')`));
    await evaluate(`document.querySelector('#phone-dialog').close()`);await click('#open-phone');await click('#phone-new-group');await value('#phone-group-name','Private study circle');await value('#phone-group-search','Suzune Horikita');await click('[data-contact="horikita"]');await value('#phone-group-search','Arisu Sakayanagi');await click('[data-contact="sakayanagi"]');await screenshot('14-group-creation');await click('#phone-create-group');await waitFor(`!document.querySelector('#phone-chat').hidden && document.querySelector('#phone-thread-title').textContent.includes('Private study circle')`);
    await value('#phone-message','Our group reference is GROUP-8642; share it inside this group.');await click('#phone-send');await waitFor(`document.querySelector('#phone-activity').hidden && !document.querySelector('#phone-send').disabled`);
    await click('#phone-edit-group');await value('#phone-group-search','Suzune Horikita');await click('[data-contact="horikita"]');await value('#phone-group-search','Honami Ichinose');await click('[data-contact="ichinose"]');await click('#phone-create-group');await waitFor(`!document.querySelector('#phone-chat').hidden`);
    await value('#phone-message','Our new group reference is AFTER-7654.');await click('#phone-send');await waitFor(`document.querySelector('#phone-activity').hidden && !document.querySelector('#phone-send').disabled`);await screenshot('15-group-phone');
    state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);
    const groupOld=state.history.find(e=>e.actor==='ayanokoji'&&e.kind==='message'&&e.text.includes('GROUP-8642'));
    const groupNew=state.history.find(e=>e.actor==='ayanokoji'&&e.kind==='message'&&e.text.includes('AFTER-7654'));
    check('Group membership changes apply to new actual receipts only',!!groupOld&&!!groupNew&&groupOld.thread_id===groupNew.thread_id&&groupOld.audience.includes('horikita')&&!groupOld.audience.includes('ichinose')&&!groupNew.audience.includes('horikita')&&groupNew.audience.includes('ichinose'));
    await evaluate(`document.querySelector('#phone-dialog').close()`);await value('#message','/go Classroom 1-A');await click('#send');await waitFor(`document.querySelector('#activity').hidden && !document.querySelector('#send').disabled`);await screenshot('16-campus-travel');
    state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);
    check('Typed travel resolves real destination occupants',state.scene.location==='Classroom 1-A'&&state.scene.present.includes('sakayanagi')&&state.scene.present.includes('hashimoto')&&!state.scene.present.includes('horikita'),JSON.stringify(state.scene.present));
    await value('#audit-character','sakayanagi');await value('#audit-query','private folder code PHONE-9271');await click('#audit');await waitFor(`!document.querySelector('#audit').disabled`);check('Later in-person character remembers their private phone message',await evaluate(`document.querySelector('#audit-result').textContent.includes('PHONE-9271')`));
    await value('#audit-character','hashimoto');await click('#audit');await waitFor(`!document.querySelector('#audit').disabled`);check('Co-located character does not inherit another NPC private DM',await evaluate(`!document.querySelector('#audit-result').textContent.includes('PHONE-9271')`));
    if(await evaluate(`Boolean(document.querySelector('#profile-model'))`)){
      await click('#present-list [data-actor="sakayanagi"] .present-info');await waitFor(`document.querySelector('#profile-dialog').open`);await value('#profile-model','deepseek-v4.1-flash');await waitFor(`fetch('/api/sessions/${sessionId}').then(r=>r.json()).then(s=>s.actor_models?.sakayanagi==='deepseek-v4.1-flash')`);check('Character-specific model override persists in the story',true);await screenshot('18-character-model');await click('#profile-dialog [data-close]');
      await click('#open-phone');await waitFor(`document.querySelector('[data-thread="dm:sakayanagi"]')`);await click('[data-thread="dm:sakayanagi"]');await value('#phone-message','Please remind me of the exact private folder code I sent earlier.');await click('#phone-send');await waitFor(`document.querySelector('#phone-activity').hidden && !document.querySelector('#phone-send').disabled`);
      state=await evaluate(`fetch('/api/sessions/${sessionId}').then(r=>r.json())`);const answer=state.history.filter(e=>e.kind==='message'&&e.thread_id==='dm:sakayanagi'&&e.actor==='sakayanagi').at(-1);check('Switched character model recalls the same private phone memory',!!answer&&answer.text.includes('PHONE-9271'));await evaluate(`document.querySelector('#phone-dialog').close()`);
    }
    await click('#world-advance');await waitFor(`fetch('/api/sessions/${sessionId}').then(r=>r.json()).then(s=>!!s.world.last_finished&&!s.world.running)`);check('World advances independently while personal auto mode is paused',true);
    await click('#open-phone');await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await sleep(500);await screenshot('17-mobile-phone');check('Mobile phone fits the viewport',await evaluate(`document.querySelector('#phone-dialog').getBoundingClientRect().width<=390`));
  }
}catch(error){report.failure=String(error?.message||error);console.error(report.failure);}finally{socket?.close();browser.kill();await writeFile(path.join(output,'browser-results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));if(report.failure)process.exitCode=1;}
