const $ = (id) => document.getElementById(id);
let config, story, sessions = [], characters = new Map(), listeners = new Set(), responders = new Set();
let kind = 'dialogue', busy = false, pendingRetry = null, castSelection = new Set(), castTarget = 'story', editing = false;
let activeBench = null, benchTimer = null;
let inspectedCharacter = null;
let stageSpeaker = null, stageStatus = '';
let autoReplies=true, audienceMode='room', feedCursor=0, polling=false, pulseAt=0, worldWorking=false;
let phoneData={contacts:[],threads:[],messages:[]}, phoneTab='chats', phoneThread=null, phoneUnread=0, noticeThread=null, pendingPhoneRetry=null;
let groupEditing=null, groupMembers=new Set(), worldPicked=new Set(), worldLocations={};
const PLAYER = 'ayanokoji';

function node(tag, cls = '', text = '') {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== '') e.textContent = text;
  return e;
}
function clear(e) { e.replaceChildren(); }
function title(id) { return characters.get(id)?.name || id; }
function fmt(n) { return new Intl.NumberFormat().format(n || 0); }
function hue(id) { return [...id].reduce((v,c)=>(v*31+c.charCodeAt(0))%360,47); }
function avatar(id, cls = 'avatar') {
  const person = characters.get(id);
  const e = node('span', cls, (person?.name || id).split(/\s+/).slice(0,2).map(n=>n[0]).join('').toUpperCase());
  e.style.setProperty('--hue',hue(id));
  const local=localStorage.getItem(`masm-avatar-${id}`);
  if(person?.avatar || local) {
    const img = node('img'); img.alt=''; img.loading='lazy'; img.src=local||`/api/avatar/${encodeURIComponent(id)}`;
    img.addEventListener('error',()=>img.remove(),{once:true});e.append(img);
  }
  return e;
}
async function api(path, options = {}) {
  const r=await fetch(path,{...options,headers:{'Content-Type':'application/json',...(options.headers||{})}});
  if(!r.ok) {let message;try{message=(await r.json()).detail}catch{}throw Error(typeof message==='string'?message:`Request failed (${r.status})`);}
  return r.json();
}
function request(method,data) { return {method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}; }
function toast(message) { const phone=$('phone-dialog');let e=$('toast');if(phone?.open){e=$('phone-alert');}e.textContent=message;e.hidden=false;clearTimeout(window.toastTimer);window.toastTimer=setTimeout(()=>e.hidden=true,4800); }
function endpoint(suffix='') { return `/api/sessions/${story.id}${suffix}`; }

async function boot() {
  try {
    config=await api('/api/config');characters=new Map(config.characters.map(c=>[c.id,c]));
    $('provider-dot').classList.toggle('off',!config.configured);
    $('provider-status').textContent=config.configured?'API key configured':'API key missing';
    for(const model of config.models){const o=node('option','',model);o.value=model;$('model').append(o);}
    $('model').value=config.default_model;
    $('player-avatar').replaceWith(avatar(PLAYER,'mini-avatar'));$('player-avatar-card').replaceWith(avatar(PLAYER,'avatar avatar-lg'));
    for(const group of [...new Set(config.characters.filter(c=>!c.player).map(c=>c.group))]) {const option=node('option','',group);option.value=group;$('roster-group').append(option);}
    $('roster-total').textContent=`${config.characters.length-1} independent characters · player reserved`;
    await loadSessions();
    const last=localStorage.getItem('masm-session');
    if(sessions.some(s=>s.id===last)) await chooseSession(last);
    else if(sessions.length) await chooseSession(sessions[0].id);
    renderPresent();
  } catch(error) { toast(error.message);$('provider-status').textContent='Connection unavailable'; }
}
async function loadSessions(){sessions=await api('/api/sessions');renderSessions();}
function renderSessions(){
  clear($('sessions'));
  if(!sessions.length){$('sessions').append(node('span','empty-note','No stories yet.'));return;}
  for(const item of sessions){const button=node('button','session-item'+(story?.id===item.id?' active':''));button.append(node('strong','',item.title),node('small','',item.scene.location));button.onclick=()=>chooseSession(item.id).catch(e=>toast(e.message));$('sessions').append(button);}
}
async function chooseSession(id){
  if(busy)return toast('A turn is running. Wait for it to finish.');
  story=await api(`/api/sessions/${id}`);localStorage.setItem('masm-session',id);
  stageSpeaker=null;stageStatus='';
  listeners=new Set(story.scene.present);responders=new Set(story.scene.present.slice(0,1));pendingRetry=null;autoReplies=true;audienceMode='room';
  feedCursor=Math.max(0,...story.history.map(event=>Number(event.id)||0));pulseAt=Date.now();
  phoneData={contacts:[],threads:[],messages:[]};phoneThread=null;phoneUnread=0;noticeThread=null;pendingPhoneRetry=null;updatePhoneBadge();$('campus-notice').hidden=true;
  if($('phone-dialog').open)$('phone-dialog').close();
  $('retry').hidden=true;setTab('play');renderStory();renderSessions();$('sidebar').classList.remove('open');
}
function renderStory(){
  if(!story){$('welcome').hidden=false;$('story').hidden=true;return;}
  if(stageSpeaker&&stageSpeaker!==PLAYER&&!story.scene.present.includes(stageSpeaker)){stageSpeaker=null;stageStatus='';}
  $('welcome').hidden=true;$('story').hidden=false;$('story-title').textContent=story.title;
  $('scene-location').textContent=story.scene.location;$('scene-moment').textContent=story.scene.moment;$('scene-setup').textContent=story.scene.setup;
  const setting=story.scene.location.toLowerCase();
  document.querySelector('.scene-bar').dataset.setting=setting.includes('library')?'library':setting.includes('rooftop')?'rooftop':setting.includes('mall')||setting.includes('café')||setting.includes('cafe')?'mall':'campus';
  $('model').value=story.model;renderMessages();renderPresent();renderMetrics(story.metrics);renderAudience();renderWorld(story.world);$('open-phone').disabled=false;
}
function renderMessages(){clear($('messages'));for(const item of story.history)appendMessage(item,false);bottom();}
function bottom(){const e=$('messages');e.scrollTop=e.scrollHeight;}
function appendMessage(event,scroll=true){
  if(isPhoneEvent(event)||!visibleToPlayer(event))return;
  const transcript=$('messages');
  if(transcript.querySelector(`[data-event-id="${event.id}"]`))return;
  const follow=scroll&&transcript.scrollHeight-transcript.scrollTop-transcript.clientHeight<110;
  let row;
  if(event.kind==='scene') {
    row=node('div','scene-event',event.text);row.dataset.eventId=event.id;transcript.append(row);if(follow)bottom();return;
  }
  row=node('article',`message ${event.actor===PLAYER?'player':''} ${event.kind==='action'?'action':event.kind==='notice'?'notice':''}${scroll?' arriving':''}`);row.dataset.eventId=event.id;
  row.style.setProperty('--speaker-hue',hue(event.actor));
  row.append(avatar(event.actor));const body=node('div','message-body');const meta=node('div','message-meta');meta.append(node('span','',title(event.actor)));
  const heard=event.audience.filter(id=>id!==event.actor).map(title);const tag=node('span','audience-tag',event.kind==='notice'?`Campus board · ${heard.length} recipients`:heard.length?`heard by ${heard.join(', ')}`:'private');tag.title=event.kind==='notice'?`Campus board recipients: ${heard.join(', ')}`:tag.textContent;meta.append(tag);
  body.append(meta,node('div','message-bubble',event.text));row.append(body);transcript.append(row);if(follow)bottom();
}
function renderStage(){
  const stage=$('stage-cast');clear(stage);
  const present=story?.scene.present||[];
  const compact=window.innerWidth<=600?2:window.innerWidth<=1040&&window.innerWidth>900?3:5;
  const shown=present.slice(0,compact);
  if(present.includes(stageSpeaker)&&!shown.includes(stageSpeaker))shown.splice(shown.length-1,1,stageSpeaker);
  for(const [index,id] of shown.entries()){
    const card=node('button','stage-person');card.type='button';card.dataset.actor=id;card.style.setProperty('--enter-delay',`${index*35}ms`);
    card.setAttribute('aria-label',`View profile of ${title(id)}`);card.title=title(id);card.onclick=()=>openProfile(id);
    card.append(avatar(id,'stage-portrait'),node('span','stage-name',title(id)));stage.append(card);
  }
  if(present.length>shown.length)stage.append(node('span','stage-more',`+${present.length-shown.length}`));
  updateStage();
}
function updateStage(){
  for(const card of $('stage-cast').querySelectorAll('.stage-person')){
    const id=card.dataset.actor;card.classList.toggle('speaking',stageSpeaker===id);card.classList.toggle('listening',listeners.has(id));
    card.classList.toggle('expected',!autoReplies&&responders.has(id));card.classList.toggle('considering',stageSpeaker===id&&stageStatus==='thinking');
  }
  for(const row of $('present-list').querySelectorAll('.present-row'))row.classList.toggle('active-speaker',row.dataset.actor===stageSpeaker&&stageStatus==='thinking');
  const caption=$('stage-caption');
  caption.textContent=stageSpeaker&&stageStatus==='thinking'?`${title(stageSpeaker)} is considering their response…`:stageSpeaker&&stageStatus==='silent'?`${title(stageSpeaker)} stayed silent`:stageSpeaker&&stageStatus==='speaking'?`${title(stageSpeaker)} · last speaker`:'Characters in this scene';
}
function setStageSpeaker(id,status){
  stageSpeaker=id;stageStatus=status;
  if(id!==PLAYER&&!Array.from($('stage-cast').querySelectorAll('.stage-person')).some(card=>card.dataset.actor===id))renderStage();else updateStage();
}
function renderPresent(){
  clear($('present-list'));$('present-count').textContent=story?.scene.present.length||0;
  const selection=$('audit-character').value;clear($('audit-character'));
  const available=story?.scene.present||[];
  const known=[...new Set([PLAYER,...available,...(story?.history||[]).flatMap(e=>e.audience)])];
  for(const id of known) {const o=node('option','',title(id));o.value=id;$('audit-character').append(o);}
  if(known.includes(selection))$('audit-character').value=selection;else if(available.length)$('audit-character').value=available[0];
  if(!available.length)$('present-list').append(node('div','empty-note','Choose who is present to start a conversation.'));
  for(const id of available){
    const person=characters.get(id);const row=node('div','present-row');row.dataset.actor=id;row.append(avatar(id));
    const info=node('button','present-info');info.title='View character profile';info.onclick=()=>openProfile(id);info.append(node('strong','',title(id)),node('small','',person.group.split(' · ')[0]));row.append(info);
    const hearing=node('button','toggle-box','◉');hearing.title=`${title(id)} hears this turn`;hearing.setAttribute('aria-label',hearing.title);hearing.setAttribute('aria-pressed',String(listeners.has(id)));hearing.disabled=busy;
    hearing.onclick=()=>{if(listeners.has(id)){listeners.delete(id);responders.delete(id);}else listeners.add(id);audienceMode=listeners.size===available.length?'room':'selected';renderPresent();renderAudience();};
    const reply=node('button','toggle-box response','✦');reply.title=`${title(id)} responds this turn`;reply.setAttribute('aria-label',reply.title);reply.setAttribute('aria-pressed',String(responders.has(id)));reply.disabled=busy||!listeners.has(id);
    reply.onclick=()=>{const wasAuto=autoReplies;autoReplies=false;if(!wasAuto&&responders.has(id))responders.delete(id);else responders.add(id);renderPresent();renderAudience();};
    row.append(hearing,reply);$('present-list').append(row);
  }
  renderStage();
}
function renderAudience(){
  const all=story&&listeners.size===story.scene.present.length;
  $('audience-toggle').textContent=all?'Everyone in room':`Private · ${listeners.size} listener${listeners.size===1?'':'s'}`;
  $('audience-toggle').classList.toggle('private',!all);
  $('auto-reply').setAttribute('aria-pressed',String(autoReplies));$('auto-reply').disabled=busy||!story;
  $('all-reply').setAttribute('aria-pressed',String(!autoReplies&&listeners.size>0&&responders.size===listeners.size));$('all-reply').disabled=busy||!story||!listeners.size;
  $('respond-count').textContent=autoReplies?'Characters decide':`${responders.size} invited`;
  $('send').disabled=busy||!story||!config?.configured;
}
function renderMetrics(metrics={}){
  $('metric-calls').textContent=fmt((metrics.chat_calls||0)+(metrics.embedding_calls||0));
  $('metric-tokens').textContent=fmt((metrics.input_tokens||0)+(metrics.output_tokens||0));
  $('metric-time').textContent=`${((metrics.chat_seconds||0)+(metrics.embedding_seconds||0)).toFixed(1)} s`;
}
function busySet(value){busy=value;$('send').disabled=value||!story||!config?.configured;$('message').disabled=value;$('model').disabled=value;$('edit-scene').disabled=value;$('add-cast').disabled=value;$('audience-toggle').disabled=value;$('new-session').disabled=value;$('phone-send').disabled=value||!config?.configured;$('phone-retry').disabled=value;$('phone-create-group').disabled=value;renderPresent();renderAudience();renderWorld(story?.world);}

async function sendTurn(retry=false){
  if(busy||!story)return;
  const text=$('message').value.trim();
  if(!retry&&!text)return;
  const data=retry?pendingRetry:{text,listeners:[...listeners],responders:[...responders],kind,auto:autoReplies,audience_mode:audienceMode,scene_revision:story.scene_revision,turn_id:crypto.randomUUID().replaceAll('-','')};
  if(!data)return;
  pendingRetry=data;$('retry').hidden=true;if(!retry)$('message').value='';busySet(true);bottom();$('activity').hidden=false;$('activity').textContent='Routing the turn to actual listeners…';
  try {
    let completed=false;
    if(data.kind==='action'||looksLikeTravel(data.text)){
      $('activity').textContent='Checking campus movement…';
      const result=await api(endpoint('/travel'),request('POST',{text:data.text,listeners:data.listeners,turn_id:data.turn_id,kind:data.kind,scene_revision:data.scene_revision,audience_mode:data.audience_mode}));
      if(result.recognized){audienceMode='room';autoReplies=true;applyStoryState(result.state);completed=true;if(result.blocked_by?.length)toast(`${result.blocked_by.map(title).join(', ')} stopped the departure. You remain here.`);else if(result.errors?.length)toast('A companion did not respond. Your departure is recorded.');}
      else completed=await streamTurn(data);
    }else completed=await streamTurn(data);
    if(completed)pendingRetry=null;else $('retry').hidden=false;
  }catch(error){toast(error.message||'Connection interrupted');if(/cast or scene changed|room changed since/i.test(error.message)){pendingRetry=null;$('message').value=data.text;$('retry').hidden=true;}else $('retry').hidden=false;}
  finally{if(stageStatus==='thinking'){stageSpeaker=null;stageStatus='';}busySet(false);$('activity').hidden=true;$('message').focus();pollWorld();}
}

const presets={
  classroom:{location:'Classroom 1-D',moment:'After classes · first year',setup:'Late afternoon sunlight crosses the classroom. Several classmates are still packing their school bags. No special exam has been announced yet.'},
  rooftop:{location:'School rooftop',moment:'Late afternoon',setup:'The rooftop is quiet. The wind is mild and the school day has ended. Only the selected characters are present.'},
  library:{location:'Library study corner',moment:'After school',setup:'A quiet study table beside the shelves. A few textbooks lie open, and the room is peaceful.'},
  mall:{location:'Keyaki Mall café',moment:'Weekend afternoon',setup:'The café is busy in the distance. The selected characters are seated at a table with some free time.'},
  exam:{location:'ANHS classroom',moment:'Special exam morning',setup:'The school has announced a competitive special exam. The characters can discuss their strategy; the exact rules will be established by the player.'},
};
function applyPreset(key){const p=presets[key];$('field-location').value=p.location;$('field-moment').value=p.moment;$('field-setup').value=p.setup;for(const button of document.querySelectorAll('[data-preset]'))button.classList.toggle('active',button.dataset.preset===key);if(!editing)renderWorldPicked();}
let scenePicked=new Set();
function openScene(edit=false){
  if(busy)return;editing=edit;const form=$('scene-dialog');$('dialog-title').textContent=edit?'Edit the scene':'Set the scene';$('save-scene').textContent=edit?'Update scene':'Start story →';$('field-title').disabled=edit;
  if(edit&&story){$('field-title').value=story.title;$('field-location').value=story.scene.location;$('field-moment').value=story.scene.moment;$('field-setup').value=story.scene.setup;scenePicked=new Set(story.scene.present);$('field-semantic').checked=story.semantic;}
  else{$('field-title').value='A new semester';scenePicked=new Set(['horikita','kushida','hirata']);worldPicked=new Set([...(config.default_world_cast||[]),...scenePicked]);worldLocations={};$('field-world-time').value='15:30';$('campus-locations').open=false;applyPreset('classroom');$('field-semantic').checked=true;}
  $('campus-setup').hidden=edit;$('field-world-time').disabled=edit;$('field-semantic').disabled=edit;renderPicked();form.showModal();
}
function renderPicked(){clear($('scene-chosen'));for(const id of scenePicked)$('scene-chosen').append(node('span','',title(id)));if(!scenePicked.size)$('scene-chosen').append(node('span','','Only you'));if(!editing)renderWorldPicked();}
function renderWorldPicked(){
  if(!$('world-chosen'))return;
  for(const id of scenePicked)worldPicked.add(id);
  worldPicked.delete(PLAYER);
  const summary=$('world-chosen');clear(summary);
  const people=[...worldPicked];for(const id of people.slice(0,7))summary.append(node('span','',title(id)));
  if(people.length>7)summary.append(node('span','',`+${people.length-7} more`));
  $('world-cast-pick').textContent=`Choose enrollment · ${people.length}`;
  const list=$('world-locations');clear(list);
  for(const id of people){
    const label=node('label','world-location-row');label.append(node('span','',title(id)));const select=node('select');select.setAttribute('aria-label',`Initial location for ${title(id)}`);
    if(scenePicked.has(id)){const option=node('option','',`${$('field-location').value||'Opening scene'} · with you`);select.append(option);select.disabled=true;}
    else{const defaultLocation=config?.default_locations?.[id];const option=node('option','',defaultLocation?`Default · ${defaultLocation}`:'Default / unknown');option.value='';select.append(option);for(const place of config?.campus_venues||[]){const o=node('option','',place);o.value=place;select.append(o);}select.value=worldLocations[id]||'';select.onchange=()=>{if(select.value)worldLocations[id]=select.value;else delete worldLocations[id];};}
    label.append(select);list.append(label);
  }
}
function openCast(target){
  if(busy)return;if(!story&&target==='story'){openScene(false);return;}
  castTarget=target;castSelection=new Set(target==='scene'?scenePicked:target==='world'?worldPicked:story.scene.present);$('roster-search').value='';$('roster-group').value='';$('cast-dialog').querySelector('h2').textContent=target==='world'?'Enroll on campus':'Choose the cast';renderRoster();$('cast-dialog').showModal();
}
function renderRoster(){
  const q=$('roster-search').value.trim().toLowerCase();const g=$('roster-group').value;clear($('roster-grid'));
  const people=config.characters.filter(c=>!c.player&&(!g||g===c.group)&&(!q||[c.name,c.group,c.id,...c.aliases].join(' ').toLowerCase().includes(q)));
  for(const person of people){const wrap=node('div','roster-entry');const item=node('button','roster-card'+(castSelection.has(person.id)?' chosen':''));item.type='button';item.append(avatar(person.id));const info=node('div');info.append(node('strong','',person.name),node('small','',person.group));item.append(info,node('span','check',castSelection.has(person.id)?'✓':'＋'));item.title=person.behavior;item.onclick=()=>{if(castSelection.has(person.id))castSelection.delete(person.id);else castSelection.add(person.id);renderRoster();};const details=node('button','profile-info','i');details.type='button';details.title=`View ${person.name} profile`;details.setAttribute('aria-label',details.title);details.onclick=()=>openProfile(person.id);wrap.append(item,details);$('roster-grid').append(wrap);}
  if(!people.length)$('roster-grid').append(node('p','empty-note','No matching characters.'));
  $('selection-count').textContent=`${castSelection.size} selected`;
}
function openProfile(id){const person=characters.get(id);if(!person)return;inspectedCharacter=id;$('profile-name').textContent=person.name;$('profile-group').textContent=person.group;$('profile-portrait').replaceChildren(avatar(id));$('profile-background').textContent=person.background;$('profile-behavior').textContent=person.behavior;const custom=localStorage.getItem(`masm-avatar-${id}`);$('profile-source').textContent=custom?'Your local profile picture':person.avatar?'Documented anime character portrait':'No verified portrait available; a unique placeholder is used.';const row=$('profile-model-row');row.hidden=!story||person.player;const select=$('profile-model');clear(select);const defaultOption=node('option','',`Story default · ${story?.model||config.default_model}`);defaultOption.value='';select.append(defaultOption);for(const model of config.models){const option=node('option','',model);option.value=model;select.append(option);}select.value=story?.actor_models?.[id]||'';select.disabled=busy;$('profile-dialog').showModal();}
function refreshProfile(){const dialog=$('profile-dialog');dialog.close();openProfile(inspectedCharacter);renderPresent();if($('cast-dialog').open)renderRoster();if(story)renderMessages();}
function updateAudienceAfterScene(oldPresent){
  const wasAll=!autoReplies&&listeners.size>0&&responders.size===listeners.size;
  const current=new Set(story.scene.present);listeners=new Set([...listeners].filter(id=>current.has(id)));responders=new Set([...responders].filter(id=>current.has(id)));
  if(audienceMode==='room')listeners=new Set(current);
  if(wasAll)responders=new Set(listeners);
  if(autoReplies&&!responders.size&&listeners.size)responders.add([...listeners][0]);
}
async function saveCast(){
  $('cast-dialog').close();if(castTarget==='scene'){scenePicked=new Set(castSelection);renderPicked();return;}
  if(castTarget==='world'){worldPicked=new Set([...castSelection,...scenePicked]);renderWorldPicked();return;}
  try{const old=new Set(story.scene.present);story=await api(endpoint('/scene'),request('PUT',{...story.scene,present:[...castSelection]}));updateAudienceAfterScene(old);renderStory();await loadSessions();}catch(e){toast(e.message);}
}
async function saveScene(event){event.preventDefault();const scene={location:$('field-location').value,moment:$('field-moment').value,setup:$('field-setup').value,present:[...scenePicked]};$('save-scene').disabled=true;
  try{if(editing){const old=new Set(story.scene.present);story=await api(endpoint('/scene'),request('PUT',scene));updateAudienceAfterScene(old);renderStory();}else{const locations=Object.fromEntries(Object.entries(worldLocations).filter(([id])=>worldPicked.has(id)&&!scenePicked.has(id)));const value=await api('/api/sessions',request('POST',{title:$('field-title').value,scene,model:$('model').value||config.default_model,semantic:$('field-semantic').checked,world_cast:[...new Set([...worldPicked,...scenePicked])],world_locations:locations,world_time:$('field-world-time').value}));await chooseSession(value.id);} $('scene-dialog').close();await loadSessions();}catch(e){toast(e.message);}finally{$('save-scene').disabled=false;}
}

function isPhoneEvent(event){return event.kind==='message'||Boolean(event.thread_id);}
function visibleToPlayer(event){return !Array.isArray(event.audience)||event.actor===PLAYER||event.audience.includes(PLAYER);}
function looksLikeTravel(text){return /^\s*(?:\*\s*)?\/go\s+/i.test(text)||/\b(?:i|i'm|we|let's|shall we)\b[\s\S]{0,100}\b(?:walk|walking|head|heading|go|going|move|moving|return|travel|leave|leaving|enter|step|arrive|meet)\b/i.test(text);}
function mergeEvent(event){
  if(!visibleToPlayer(event)||!story)return;
  feedCursor=Math.max(feedCursor,Number(event.id)||0);
  if(story.history.some(item=>item.id===event.id))return;
  story.history.push(event);
  if(isPhoneEvent(event)){
    if(!phoneData.messages.some(item=>item.id===event.id))phoneData.messages.push(event);
    if(event.actor!==PLAYER&&(!$('phone-dialog').open||phoneThread?.id!==event.thread_id)){
      phoneUnread++;noticeThread=event.thread_id;updatePhoneBadge();
      $('campus-notice-text').textContent=`New message from ${title(event.actor)}`;$('campus-notice').hidden=false;
    }
    if($('phone-dialog').open)renderPhone();
  }else{appendMessage(event);if(event.kind==='notice'&&event.actor!==PLAYER){noticeThread=`dm:${event.actor}`;$('campus-notice-text').textContent=`Campus board · ${title(event.actor)} posted an announcement`;$('campus-notice').hidden=false;}}
}
function updateSceneDisplay(previous){
  const changed=JSON.stringify(previous)!==JSON.stringify(story.scene);
  if(!changed)return;
  if(stageSpeaker&&stageSpeaker!==PLAYER&&!story.scene.present.includes(stageSpeaker)){stageSpeaker=null;stageStatus='';}
  updateAudienceAfterScene(new Set(previous?.present||[]));
  $('scene-location').textContent=story.scene.location;$('scene-moment').textContent=story.scene.moment;$('scene-setup').textContent=story.scene.setup;
  const place=story.scene.location.toLowerCase();document.querySelector('.scene-bar').dataset.setting=place.includes('library')?'library':place.includes('rooftop')?'rooftop':place.includes('mall')||place.includes('café')||place.includes('cafe')?'mall':'campus';
  renderPresent();renderAudience();
}
function applyStoryState(state){
  if(!state||state.id&&state.id!==story?.id)return;
  const old=story.scene, history=story.history;
  story={...story,...state,history};
  for(const event of state.history||[])mergeEvent(event);
  updateSceneDisplay(old);renderWorld(story.world);renderMetrics(story.metrics);
}
async function streamTurn(data,phone=false){
  const activity=phone?$('phone-activity'):$('activity');
  const response=await fetch(endpoint('/turn'),request('POST',data));
  if(!response.ok){let detail;try{detail=(await response.json()).detail}catch{}throw Error(typeof detail==='string'?detail:`Turn failed (${response.status})`);}
  const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',completed=false;
  const consume=line=>{
    if(!line.trim())return;const event=JSON.parse(line);
    if(event.type==='event'){mergeEvent(event.event);if(!phone&&!isPhoneEvent(event.event)&&event.event.kind!=='scene')setStageSpeaker(event.event.actor,'speaking');}
    if(event.type==='thinking'){if(!phone)setStageSpeaker(event.actor,'thinking');activity.textContent=phone?`${title(event.actor)} is considering a reply…`:`${title(event.actor)} is considering their own memories…`;}
    if(event.type==='responded'){if(!phone)setStageSpeaker(event.actor,event.silent?'silent':'speaking');activity.textContent=event.privacy_withheld?`${title(event.actor)} kept their reply private.`:event.silent?`${title(event.actor)} stayed silent.`:`${title(event.actor)} replied.`;}
    if(event.type==='error'){if(event.fatal)throw Error(event.error);toast(event.error);}
    if(event.type==='done'){applyStoryState(event.state);completed=!event.errors?.length;}
  };
  while(true){const part=await reader.read();if(part.done)break;buffer+=decoder.decode(part.value,{stream:true});let index;while((index=buffer.indexOf('\n'))>=0){consume(buffer.slice(0,index));buffer=buffer.slice(index+1);}}
  buffer+=decoder.decode();if(buffer.trim())consume(buffer);
  return completed;
}
function renderWorld(world){
  $('world-controls').hidden=!story||!world;
  if(!world)return;
  const clock=typeof world.clock==='string'?world.clock:'—';$('world-clock').textContent=clock;$('phone-clock').textContent=clock;
  $('world-status').textContent=world.running?'Campus active · processing':world.enabled?'Campus live':'Campus paused';
  $('world-dot').classList.toggle('off',!world.enabled);$('world-dot').classList.toggle('working',Boolean(world.running));
  $('world-toggle').textContent=world.enabled?'Pause':'Resume';$('world-toggle').disabled=busy||worldWorking;
  $('world-advance').disabled=busy||worldWorking||Boolean(world.running);
}
async function pollWorld(force=false){
  if(!story||busy||polling||(!force&&(document.hidden||($('play-view').hidden&&!$('phone-dialog').open))))return;
  polling=true;const id=story.id;const base=`/api/sessions/${id}`;
  try{
    const interval=Math.max(8,Math.min(12,story.world?.interval_seconds||45))*1000;
    if(force||story.world?.enabled&&Date.now()-pulseAt>=interval){pulseAt=Date.now();const result=await api(base+'/world/pulse',request('POST',{force}));if(story?.id!==id||busy)return;story.world=result.world||story.world;renderWorld(story.world);}
    const result=await api(`${base}/world/feed?after=${feedCursor}`);
    if(story?.id!==id||busy)return;
    const old=story.scene;for(const event of result.events||[])mergeEvent(event);
    if(result.scene)story.scene=result.scene;if(result.scene_revision!==undefined)story.scene_revision=result.scene_revision;
    story.world=result.world||story.world;updateSceneDisplay(old);renderWorld(story.world);
    if($('phone-dialog').open)await refreshPhone(false);
  }catch(e){if(force)toast(e.message);}finally{polling=false;}
}
async function changeWorld(){
  if(!story||busy||worldWorking)return;
  worldWorking=true;const id=story.id;renderWorld(story.world);try{const result=await api(endpoint('/world/settings'),request('PUT',{enabled:!story.world?.enabled}));if(story?.id===id){story.world=result.world;pulseAt=Date.now();}}catch(e){toast(e.message);}finally{worldWorking=false;renderWorld(story?.world);}
}
function updatePhoneBadge(){const badge=$('phone-badge');badge.hidden=!phoneUnread;badge.textContent=phoneUnread>99?'99+':String(phoneUnread);}
function contactList(){
  const byId=new Map(phoneData.contacts.map(contact=>[contact.id,contact]));
  return [...characters.values()].filter(person=>!person.player).map(person=>({id:person.id,online:false,here:false,enrolled:false,location_known:false,...byId.get(person.id)}));
}
function contactStatus(contact){if(contact.here)return 'With you';if(contact.location_known&&contact.location)return `Last known · ${contact.location}`;return contact.enrolled?'? Last known location':'? Location unknown · not enrolled';}
function contactRow(contact,callback,selected){
  const row=node('button','phone-contact');row.type='button';row.dataset.contact=contact.id;
  if(selected!==undefined)row.setAttribute('aria-pressed',String(selected));row.title=contact.online||contact.here?'Currently active':'No recent visible activity';
  const portrait=node('span','phone-contact-portrait');portrait.append(avatar(contact.id),node('span',`contact-ping ${contact.online||contact.here?'online':'offline'}`));
  const info=node('span','phone-contact-info');info.append(node('strong','',title(contact.id)),node('small',contact.here?'with-you':'',contactStatus(contact)));
  row.append(portrait,info,node('span','phone-row-arrow',selected===undefined?'›':selected?'✓':'＋'));row.classList.toggle('selected',Boolean(selected));
  row.onclick=callback;return row;
}
function directThread(id){return {id:`dm:${id}`,name:title(id),members:[PLAYER,id],kind:'dm'};}
function getThread(id){return phoneData.threads.find(thread=>thread.id===id)||(id?.startsWith('dm:')?directThread(id.slice(3)):null);}
function threadName(thread){return thread.name||thread.members?.filter(id=>id!==PLAYER).map(title).join(', ')||'Chat';}
function threadMessages(id){return phoneData.messages.filter(event=>event.thread_id===id).sort((a,b)=>Number(a.id)-Number(b.id));}
function renderPhoneHome(){
  const list=$('phone-list');clear(list);const q=$('phone-search').value.trim().toLowerCase();
  $('phone-tab-chats').setAttribute('aria-selected',String(phoneTab==='chats'));$('phone-tab-contacts').setAttribute('aria-selected',String(phoneTab==='contacts'));
  if(phoneTab==='contacts'){
    const contacts=contactList().filter(contact=>`${title(contact.id)} ${contact.id} ${contact.location||''} ${characters.get(contact.id)?.group||''}`.toLowerCase().includes(q));
    contacts.sort((a,b)=>Number(b.here)-Number(a.here)||Number(b.online)-Number(a.online)||title(a.id).localeCompare(title(b.id)));
    for(const contact of contacts)list.append(contactRow(contact,()=>openPhoneThread(directThread(contact.id))));
    if(!contacts.length)list.append(node('div','phone-empty','No matching contacts.'));return;
  }
  const threads=new Map(phoneData.threads.map(thread=>[thread.id,thread]));for(const event of phoneData.messages){const thread=getThread(event.thread_id);if(thread)threads.set(thread.id,thread);}
  const visible=[...threads.values()].filter(thread=>threadName(thread).toLowerCase().includes(q));visible.sort((a,b)=>(Number(threadMessages(b.id).at(-1)?.id)||0)-(Number(threadMessages(a.id).at(-1)?.id)||0));
  for(const thread of visible){const row=node('button','phone-contact');row.type='button';row.dataset.thread=thread.id;const person=thread.members?.find(id=>id!==PLAYER);const portrait=thread.kind==='group'||thread.id.startsWith('grp-')?node('span','phone-group-avatar','♧'):avatar(person||thread.id.slice(3));const info=node('span','phone-contact-info');const last=threadMessages(thread.id).at(-1);info.append(node('strong','',threadName(thread)),node('small','',last?`${last.actor===PLAYER?'You':title(last.actor)}: ${last.text}`:'No messages yet'));row.append(portrait,info,node('span','phone-row-arrow','›'));row.onclick=()=>openPhoneThread(thread);list.append(row);}
  if(!visible.length){list.append(node('div','phone-empty',q?'No matching chats.':'No chats yet. Pick a contact to start talking.'));if(!q){const choose=node('button','phone-empty-link','Browse contacts');choose.onclick=()=>{phoneTab='contacts';renderPhoneHome();};list.append(choose);}}
}
function openPhoneThread(thread){phoneThread=thread;$('phone-home').hidden=true;$('phone-group').hidden=true;$('phone-chat').hidden=false;renderPhoneChat(true);$('phone-message').focus();}
function renderPhoneChat(scroll=false){
  if(!phoneThread)return;phoneThread=getThread(phoneThread.id)||phoneThread;
  const group=phoneThread.kind==='group'||phoneThread.id.startsWith('grp-');const target=phoneThread.members?.find(id=>id!==PLAYER)||phoneThread.id.slice(3);
  $('phone-thread-avatar').replaceChildren(group?node('span','phone-group-avatar','♧'):avatar(target));$('phone-thread-title').textContent=threadName(phoneThread);
  const contact=contactList().find(item=>item.id===target);$('phone-thread-status').textContent=group?`${phoneThread.members.filter(id=>id!==PLAYER).length+1} members`:contact?contactStatus(contact):'Location unknown';$('phone-edit-group').hidden=!group;
  const list=$('phone-history');const follow=scroll||list.scrollHeight-list.scrollTop-list.clientHeight<75;clear(list);
  const messages=threadMessages(phoneThread.id);
  if(!messages.length)list.append(node('div','phone-empty','Send a message to begin.'));
  for(const event of messages){if(!visibleToPlayer(event))continue;if(event.kind==='phone_system'){list.append(node('div','phone-system',event.text));continue;}const row=node('div',`phone-message-row ${event.actor===PLAYER?'own':''}`);row.dataset.eventId=event.id;if(event.actor!==PLAYER&&group)row.append(node('span','phone-speaker',title(event.actor)));row.append(node('div','phone-bubble',event.text));list.append(row);}
  if(follow)list.scrollTop=list.scrollHeight;
  $('phone-retry').hidden=pendingPhoneRetry?.thread_id!==phoneThread.id;
}
function renderPhone(){if(!$('phone-group').hidden)return;if(!$('phone-chat').hidden)renderPhoneChat();else renderPhoneHome();}
async function refreshPhone(showError=true){
  if(!story)return;const id=story.id;
  try{const data=await api(endpoint('/phone'));if(story?.id!==id)return;const next={contacts:data.contacts||[],threads:data.threads||[],messages:(data.messages||[]).filter(visibleToPlayer)};const changed=JSON.stringify(phoneData)!==JSON.stringify(next);phoneData=next;if(changed){const top=$('phone-list').scrollTop;renderPhone();$('phone-list').scrollTop=top;}}catch(e){if(showError)toast(e.message);}
}
async function openPhone(threadId=null){
  if(!story)return;phoneUnread=0;updatePhoneBadge();$('campus-notice').hidden=true;$('phone-home').hidden=false;$('phone-chat').hidden=true;$('phone-group').hidden=true;$('phone-search').value='';phoneTab='chats';phoneThread=null;
  if(!$('phone-dialog').open)$('phone-dialog').showModal();renderPhoneHome();await refreshPhone();if(threadId){const thread=getThread(threadId);if(thread)openPhoneThread(thread);}
}
async function sendPhone(retry=false){
  if(!phoneThread||busy||!story)return;const text=$('phone-message').value.trim();if(!retry&&!text)return;
  const data=retry?pendingPhoneRetry:{text,kind:'message',thread_id:phoneThread.id,listeners:[],responders:[],auto:true,turn_id:crypto.randomUUID().replaceAll('-','')};if(!data)return;
  pendingPhoneRetry=data;if(!retry)$('phone-message').value='';$('phone-retry').hidden=true;busySet(true);$('phone-activity').hidden=false;$('phone-activity').textContent='Delivering message…';
  try{if(await streamTurn(data,true))pendingPhoneRetry=null;await refreshPhone();}catch(e){toast(e.message);if(/membership changed/i.test(e.message)){pendingPhoneRetry=null;$('phone-message').value=data.text;await refreshPhone(false);}}finally{busySet(false);$('phone-activity').hidden=true;renderPhoneChat(true);if($('phone-dialog').open)$('phone-message').focus();}
}
function openGroup(edit=false){
  groupEditing=edit?phoneThread:null;groupMembers=new Set(groupEditing?.members?.filter(id=>id!==PLAYER)||[]);
  $('phone-group-title').textContent=edit?'Edit group':'New group';$('phone-create-group').textContent=edit?'Save group':'Create group';$('phone-group-name').value=edit?threadName(groupEditing):'';$('phone-group-search').value='';
  $('phone-home').hidden=true;$('phone-chat').hidden=true;$('phone-group').hidden=false;renderGroupList();$('phone-group-name').focus();
}
function renderGroupList(){const list=$('phone-group-list');clear(list);const q=$('phone-group-search').value.trim().toLowerCase();for(const contact of contactList().filter(c=>title(c.id).toLowerCase().includes(q)))list.append(contactRow(contact,()=>{if(groupMembers.has(contact.id))groupMembers.delete(contact.id);else if(groupMembers.size<11)groupMembers.add(contact.id);else return toast('A group can include up to eleven other students.');renderGroupList();},groupMembers.has(contact.id)));$('phone-group-count').textContent=`${groupMembers.size}/11 selected`;}
async function savePhoneGroup(){
  const name=$('phone-group-name').value.trim();if(!name||!groupMembers.size)return toast('Enter a group name and choose members.');if(busy)return;
  const button=$('phone-create-group');button.disabled=true;
  try{const result=await api(endpoint(groupEditing?`/phone/groups/${encodeURIComponent(groupEditing.id)}`:'/phone/groups'),request(groupEditing?'PUT':'POST',{name,members:[...groupMembers]}));await refreshPhone();openPhoneThread(result.thread);}catch(e){toast(e.message);}finally{button.disabled=false;}
}

async function audit(){if(!story)return toast('Start a story first.');const query=$('audit-query').value.trim();if(!query)return toast('Enter a memory search.');$('audit').disabled=true;try{const result=await api(endpoint('/recall'),request('POST',{actor:$('audit-character').value,query,semantic:false}));$('audit-result').hidden=false;$('audit-result').textContent=result.context||'No evidence.';}catch(e){toast(e.message);}finally{$('audit').disabled=false;}}
async function exportMemory(){if(!story)return;try{const result=await api(endpoint('/export/'+$('audit-character').value),request('POST',{}));toast(`Exported ${result.memories} memories to ${result.directory}`);}catch(e){toast(e.message);}}
function setTab(tab){for(const b of document.querySelectorAll('[data-tab]'))b.classList.toggle('active',b.dataset.tab===tab);$('play-view').hidden=tab!=='play';$('bench-view').hidden=tab!=='bench';if(tab==='bench'){loadBench();clearInterval(benchTimer);benchTimer=setInterval(loadBench,10000);}else clearInterval(benchTimer);}
async function loadBench(){
  try{
    const runs=await api('/api/benchmarks');clear($('bench-cards'));
    if(!runs.length){$('bench-cards').append(node('p','empty-note','No benchmark runs have been recorded yet.'));return;}
    if(!activeBench)activeBench=`${runs[0].run}/${runs[0].model}/${runs[0].seed}`;
    for(const run of runs){
      const id=`${run.run}/${run.model}/${run.seed}`;
      const card=node('button','bench-card'+(id===activeBench?' active':''));
      const stopped=run.status==='stopped';
      const status=node('div','bench-status'+(stopped?' stopped':''));
      status.append(node('span','dot'),node('span','',stopped?'Stopped early':run.complete?'Completed':'Running'));
      card.append(status,node('h3','',run.model),node('p','',`${run.run} · ${run.turns} ${run.kind==='campus'?'steps':'turns'}`));
      const track=node('div','progress-track');const fill=node('div','progress-fill');
      fill.style.width=`${Math.min(100,run.turns/(run.target_turns||106)*100)}%`;track.append(fill);card.append(track);
      const privacyChecks=run.probes.flatMap(probe=>Object.values(probe.context_leaks||{}));
      const disclosures=run.probes.flatMap(probe=>Object.values(probe.leaks||{}));
      const leakCount=privacyChecks.concat(disclosures).filter(Boolean).length;
      const mean=run.summary?.mean_turn_seconds;
      const metrics=[[run.run==='campus-persona'?'Strategy checks':'Recall probes',`${run.probes.filter(x=>x.passed).length}/${run.probes.length}`],
        ['Mean turn',typeof mean==='number'?`${mean.toFixed(2)} s`:'—'],
        ['Model calls',fmt(run.metrics.chat_calls)],['Embedding calls',fmt(run.metrics.embedding_calls)],
        ['Chat tokens',fmt((run.metrics.input_tokens||0)+(run.metrics.output_tokens||0))],
        ['Privacy leaks',privacyChecks.length?fmt(leakCount):'—']];
      if(run.kind==='campus'&&run.summary?.receipt_audience_checks){metrics.push(['Receipt checks',fmt(run.summary.receipt_audience_checks)]);if(run.summary.retrieval_evidence_total)metrics.push(['Evidence retrieved',`${run.summary.retrieval_evidence_hits}/${run.summary.retrieval_evidence_total}`]);}
      const grid=node('div','bench-mini');
      for(const [label,value] of metrics){const cell=node('div');cell.append(node('span','',label),node('strong','',value));grid.append(cell);}
      card.append(grid);card.onclick=()=>{activeBench=id;renderBenchDetail(run);loadBench();};$('bench-cards').append(card);
      if(id===activeBench)renderBenchDetail(run);
    }
  }catch(e){toast(e.message);}
}
function renderBenchDetail(run){clear($('bench-detail'));$('bench-detail').append(node('h3','',`${run.model} · recall and privacy checks`));if(!run.probes.length)$('bench-detail').append(node('p','empty-note','Long-horizon probes will appear after the run reaches its checkpoints.'));for(const probe of run.probes){const p=node('article','probe');const header=node('h4');header.append(node('span','',probe.name.replaceAll('_',' ')),node('span',probe.passed?'pass':'fail',probe.passed?'PASS':'FAIL'));p.append(header,node('p','',probe.actual||'No response'));$('bench-detail').append(p);}}

$('new-session').onclick=()=>openScene();$('welcome-start').onclick=()=>openScene();$('edit-scene').onclick=()=>openScene(true);$('add-cast').onclick=()=>openCast('story');$('scene-pick').onclick=()=>openCast('scene');$('scene-form').onsubmit=saveScene;$('apply-cast').onclick=saveCast;$('roster-search').oninput=renderRoster;$('roster-group').onchange=renderRoster;
for(const b of document.querySelectorAll('[data-close]'))b.onclick=()=>b.closest('dialog').close();for(const b of document.querySelectorAll('[data-preset]'))b.onclick=()=>applyPreset(b.dataset.preset);for(const b of document.querySelectorAll('[data-tab]'))b.onclick=()=>setTab(b.dataset.tab);
for(const b of document.querySelectorAll('[data-kind]'))b.onclick=()=>{kind=b.dataset.kind;for(const item of document.querySelectorAll('[data-kind]'))item.classList.toggle('active',item===b);$('message').placeholder=kind==='action'?'Describe your action as Kiyotaka…':'Speak as Kiyotaka Ayanokoji…';};
$('audience-toggle').onclick=()=>{if(busy||!story)return;if(listeners.size===story.scene.present.length){const selected=[...responders].filter(id=>story.scene.present.includes(id));listeners=new Set(selected.length&&selected.length<story.scene.present.length?selected:story.scene.present.slice(0,1));audienceMode='selected';}else{listeners=new Set(story.scene.present);audienceMode='room';}responders=new Set([...responders].filter(id=>listeners.has(id)));renderPresent();renderAudience();};
$('auto-reply').onclick=()=>{autoReplies=!autoReplies;renderPresent();renderAudience();};
$('all-reply').onclick=()=>{autoReplies=false;responders=new Set(listeners);renderPresent();renderAudience();};
$('send').onclick=()=>sendTurn();$('retry').onclick=()=>sendTurn(true);$('message').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendTurn();}};
$('model').onchange=async()=>{if(story&&!busy){try{story=await api(endpoint('/model'),request('PUT',{model:$('model').value}));renderMetrics(story.metrics);}catch(e){toast(e.message);}}};
$('audit').onclick=audit;$('export').onclick=exportMemory;$('refresh-bench').onclick=loadBench;$('menu').onclick=()=>{$('sidebar').classList.toggle('open');$('cast-panel').classList.remove('open');};$('mobile-cast').onclick=()=>{$('cast-panel').classList.toggle('open');$('sidebar').classList.remove('open');};
$('close-cast').onclick=()=>{$('cast-panel').classList.remove('open');};
function setFocus(enabled){
  document.querySelector('.app-shell').classList.toggle('focus-mode',enabled);
  $('focus-mode').setAttribute('aria-pressed',String(enabled));
  $('sidebar').classList.remove('open');$('cast-panel').classList.remove('open');renderStage();
}
$('focus-mode').onclick=()=>setFocus(!document.querySelector('.app-shell').classList.contains('focus-mode'));
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&!document.querySelector('dialog[open]')){
    if($('sidebar').classList.contains('open')||$('cast-panel').classList.contains('open')){
      $('sidebar').classList.remove('open');$('cast-panel').classList.remove('open');
    }else if(document.querySelector('.app-shell').classList.contains('focus-mode'))setFocus(false);
  }
});
$('workspace').addEventListener('click',event=>{if(!event.target.closest('#menu,#mobile-cast')){$('sidebar').classList.remove('open');$('cast-panel').classList.remove('open');}});
window.addEventListener('resize',()=>{if(story)renderStage();});
$('profile-upload').onchange=()=>{const file=$('profile-upload').files[0];if(!file||!inspectedCharacter)return;if(file.size>1000000||!['image/png','image/jpeg','image/webp'].includes(file.type)){toast('Choose a PNG, JPG or WebP under 1 MB.');return;}const reader=new FileReader();reader.onload=()=>{try{localStorage.setItem(`masm-avatar-${inspectedCharacter}`,reader.result);refreshProfile();}catch{toast('Browser storage is full.');}};reader.readAsDataURL(file);};$('profile-reset').onclick=()=>{if(inspectedCharacter){localStorage.removeItem(`masm-avatar-${inspectedCharacter}`);refreshProfile();}};
$('profile-model').onchange=async()=>{if(!story||!inspectedCharacter||busy)return;try{const result=await api(endpoint(`/actors/${encodeURIComponent(inspectedCharacter)}/model`),request('PUT',{model:$('profile-model').value||null}));story.actor_models=story.actor_models||{};if(result.model)story.actor_models[inspectedCharacter]=result.model;else delete story.actor_models[inspectedCharacter];}catch(e){toast(e.message);}};
const campusSetup=$('campus-setup-template').content.cloneNode(true);$('scene-form').insertBefore(campusSetup,$('field-semantic').closest('label'));
const phoneAlert=node('div','phone-alert');phoneAlert.id='phone-alert';phoneAlert.setAttribute('role','alert');phoneAlert.hidden=true;document.querySelector('.phone-screen').append(phoneAlert);$('phone-group-name').maxLength=80;
$('world-cast-pick').onclick=()=>openCast('world');$('field-location').onchange=()=>{if(!editing)renderWorldPicked();};
$('world-toggle').onclick=changeWorld;$('world-advance').onclick=async()=>{worldWorking=true;renderWorld(story?.world);try{await pollWorld(true);}finally{worldWorking=false;renderWorld(story?.world);}};
$('open-phone').onclick=()=>openPhone();$('notice-phone').onclick=()=>openPhone(noticeThread);$('dismiss-notice').onclick=()=>{$('campus-notice').hidden=true;};$('phone-close').onclick=()=>$('phone-dialog').close();
$('phone-tab-chats').onclick=()=>{phoneTab='chats';renderPhoneHome();};$('phone-tab-contacts').onclick=()=>{phoneTab='contacts';renderPhoneHome();};$('phone-search').oninput=renderPhoneHome;
$('phone-back').onclick=()=>{phoneThread=null;$('phone-chat').hidden=true;$('phone-home').hidden=false;renderPhoneHome();};
$('phone-compose').onsubmit=event=>{event.preventDefault();sendPhone();};$('phone-retry').onclick=()=>sendPhone(true);
$('phone-new-group').onclick=()=>openGroup();$('phone-edit-group').onclick=()=>openGroup(true);$('phone-group-search').oninput=renderGroupList;$('phone-create-group').onclick=savePhoneGroup;
$('phone-group-back').onclick=()=>{if(groupEditing)openPhoneThread(groupEditing);else{$('phone-group').hidden=true;$('phone-home').hidden=false;renderPhoneHome();}};
setInterval(()=>pollWorld(),3000);
boot();
