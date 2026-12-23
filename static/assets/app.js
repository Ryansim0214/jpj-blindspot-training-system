'use strict';
const $ = (selector) => document.querySelector(selector);
const page = document.body?.dataset.page;
const role = document.body?.dataset.role;
let csrf = $('meta[name="csrf-token"]')?.content || '';
function setProps(selector, values) {
  const node = $(selector);
  if (node) Object.assign(node, values);
}
function setText(selector, text) { setProps(selector, {textContent: text}); }
function setHtml(selector, html) { setProps(selector, {innerHTML: html}); }
function fieldOf(form, name) { return form?.elements.namedItem(name); }
function fillForm(form, values) {
  for (const [name, value] of Object.entries(values)) {
    const control = fieldOf(form, name);
    if (control) control.value = value ?? '';
  }
}

const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const date = value => value ? new Date(value + (value.endsWith('Z') ? '' : 'Z')).toLocaleString('en-MY', {timeZone:'Asia/Kuala_Lumpur'}) : 'In progress';
let toastTimer;
function notice(text, type='success'){
  const box=$('#notice');
  if (!box) return;
  box.textContent=text;box.className=type===true?'error':type;box.hidden=false;
  clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,3500);
}
function confirmAction(text, action='Confirm'){
  const dialog=$('#confirm-dialog');
  if(!dialog || dialog.open || !$('#confirm-message') || !$('#confirm-action'))return Promise.resolve(false);
  setText('#confirm-message', text);setText('#confirm-action', action);
  dialog.returnValue='cancel';dialog.showModal();
  return new Promise(resolve=>dialog.addEventListener('close',()=>resolve(dialog.returnValue==='yes'),{once:true}));
}
async function api(path, method='GET', data) {
  const response = await fetch(path, {method, credentials:'same-origin', headers:{'Content-Type':'application/json', 'X-CSRF-Token':csrf}, body:data===undefined?undefined:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) {
    if (response.status===401 && !['login','register'].includes(page)) location.href='/login';
    const detail = result.detail;
    const error = new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map(x=>`${x.loc.at(-1)}: ${x.msg}`).join('\n'):detail?.message || 'Request failed');
    error.detail = detail;
    throw error;
  }
  return result;
}
function handle(element, event, fn) { element?.addEventListener(event, async e=>{if(event==='submit')e.preventDefault();try{await fn(e);}catch(error){notice(error.message,true);}}); }
function formObject(form) { return Object.fromEntries(new FormData(form)); }
async function loadStudents() {
  const students=await api('/api/students');
  const select=$('#student-select');
  if(select) {
    select.innerHTML=students.map(x=>`<option value="${x.id}">${esc(x.name)}${x.student_id?' · '+esc(x.student_id):''} (${x.license_class})</option>`).join('');
    if(!students.length) notice(role==='instructor'?'Accept a learner in Student roster first.':'No active learner available.',true);
  }
  return students;
}
handle($('#logout'),'click',async()=>{await api('/api/logout','POST');sessionStorage.clear();location.href='/login';});
const authForm = $('#auth-form');
const registrationLabels = {name:'Full name', email:'Email', password:'Password', student_id:'IC / Student ID'};
function registrationError(form, name, message) {
  const input = fieldOf(form, name);
  if (!input) return;
  if (message) input.setAttribute('aria-invalid', 'true');
  else input.removeAttribute('aria-invalid');
  setText('#error-' + name, message);
}
if (authForm && page === 'register') {
  authForm.noValidate = true;
  handle(authForm, 'input', event => {
    if (event.target.name in registrationLabels) registrationError(authForm, event.target.name, '');
  });
}
function validateRegistration(form) {
  let first;
  for (const [name,label] of Object.entries(registrationLabels)) {
    const input = fieldOf(form, name);
    if (!input) continue;
    const value = name === 'password' ? input.value : input.value.trim();
    let message = '';
    if (input.required && !value) message = label + ' is required.';
    else if (name === 'password' && value.length < 12) message = 'Use at least 12 characters for your password.';
    else if (name === 'email' && (!input.validity.valid || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value))) message = 'Enter a complete email address.';
    else if (value && value.length < input.minLength) message = 'Use at least ' + input.minLength + ' characters.';
    registrationError(form, name, message);
    if (message && !first) first = input;
  }
  first?.focus();
  return !first;
}
handle(authForm, 'submit', async event => {
  const form = event.target;
  if (page === 'register' && !validateRegistration(form)) return;
  try {
    const result = await api('/api/' + page, 'POST', formObject(form));
    if (page === 'register') {
      localStorage.setItem('jpj.roster-updated', String(Date.now()));
      sessionStorage.setItem('jpj.flash', 'Account created. Sign in to your learner workspace.');
      location.href = '/login';
    } else {
      csrf = result.csrf; sessionStorage.clear(); location.href = '/overview';
    }
  } catch (error) {
    if (page !== 'register') throw error;
    const errors = Array.isArray(error.detail)
      ? error.detail.map(item => [item.loc.at(-1), item.msg])
      : [[error.detail?.field, error.message]];
    if (!errors.every(([name]) => name in registrationLabels)) throw error;
    for (const [name,message] of errors) registrationError(form, name, message);
    fieldOf(form, errors[0][0])?.focus();
  }
});

const navToggle = $('#nav-toggle');
const sidebar = navToggle?.closest('.sidebar');
function toggleMenu(open) {
  sidebar?.classList.toggle('menu-open', open);
  navToggle?.setAttribute('aria-expanded', String(open));
}
if (navToggle && sidebar && $('#workspace-menu')) {
  sidebar.classList.add('menu-ready');
  navToggle.hidden = false;
  handle(navToggle, 'click', () => toggleMenu(navToggle.getAttribute('aria-expanded') !== 'true'));
  handle(sidebar, 'keydown', event => {
    if (event.key === 'Escape' && sidebar.classList.contains('menu-open')) {
      toggleMenu(false);
      navToggle.focus();
    }
  });
}

let rosterRevision = 0, lastRoster = '';
async function roster() {
  const revision = ++rosterRevision;
  const [rookies, students]=await Promise.all([api('/api/rookies'),api('/api/students')]);
  const snapshot = JSON.stringify([rookies, students]);
  if (revision !== rosterRevision || snapshot === lastRoster) return;
  lastRoster = snapshot;
  const row=(x,action)=>`<div class="list-row"><div><strong>${esc(x.name)}</strong><small>${x.student_id?esc(x.student_id)+' · ':''}Class ${x.license_class}</small></div><button data-student="${x.id}" data-action="${action}" class="${action==='claim'?'primary':''}">${action==='claim'?'Accept learner +':'Release'}</button></div>`;
  setHtml('#rookie-list', rookies.map(x=>row(x,'claim')).join('')||'<p class="empty">No unassigned learners.</p>');
  setHtml('#roster-list', students.map(x=>row(x,'release')).join('')||'<p class="empty">Your accepted learners will appear here.</p>');
}
if (page === 'rookies') {
  const refreshVisible = () => { if (!document.hidden) return roster(); };
  handle(window, 'storage', event => { if (event.key === 'jpj.roster-updated') return refreshVisible(); });
  handle(document, 'visibilitychange', refreshVisible);
  // Separate browser profiles have isolated storage. Refresh the visible instructor roster there too.
  const timer = setInterval(() => { if (!document.hidden) roster().catch(error => notice(error.message, true)); }, 3000);
  window.addEventListener('pagehide', () => clearInterval(timer), {once:true});
}
handle(document.body,'click',async e=>{
  const button=e.target.closest?.('[data-student]');
  if(!button)return;
  if(button.dataset.action==='release' && !await confirmAction('Release this learner from your roster?', 'Release learner'))return;
  await api(`/api/rookies/${button.dataset.student}/claim`,button.dataset.action==='claim'?'POST':'DELETE');
  localStorage.setItem('jpj.roster-updated', String(Date.now()));
  await roster();notice('Roster updated.');
});
handle($('#checklist-form'),'submit',async e=>{
  const data=formObject(e.target);data.student_id=Number(data.student_id);
  for(const key of ['mirrors','posture','seatbelt','handbrake'])data[key]=fieldOf(e.target,key)?.checked ?? false;
  const result=await api('/api/checklists','POST',data);
  if(!result.verified){notice('Checklist attempt saved. Verify all four checks before continuing.','warning');return;}
  sessionStorage.setItem('jpj.flash','Checklist verified. You can start the camera session.');sessionStorage.setItem('checklist',result.id);location.href='/blindspot-session';
});
let sessionId=null, socket=null, polling=null;
let audioEnabled=localStorage.getItem('jpj.audio')!=='muted';
let audioContext=null, audioUnlocked=false;
function audioLabel(){
  const button=$('#enable-audio');
  if(button){button.textContent='Audio alerts: '+(audioEnabled?'On':'Muted');button.setAttribute('aria-pressed',String(audioEnabled));}
}
function unlockAudio(){
  audioUnlocked=true;
  try{
    const Context=window.AudioContext||window.webkitAudioContext;
    if(Context && !audioContext)audioContext=new Context();
    if(audioContext?.state==='suspended')audioContext.resume().catch(()=>{});
  }catch{/* Visual feedback remains available. */}
}
function playOutcome(data){
  const outcome=data.outcome;
  if(!data.last_event_id||!['pass','violation'].includes(outcome))return;
  const key='jpj.audio.event.'+sessionId;
  const id=String(data.last_event_id);
  if(sessionStorage.getItem(key)===id)return;
  sessionStorage.setItem(key,id);
  if(!audioEnabled||!audioUnlocked)return;
  const passed=outcome==='pass';
  if(audioContext?.state==='running'){
    const start=audioContext.currentTime;
    (passed?[523,784]:[310]).forEach((freq,i)=>{
      const osc=audioContext.createOscillator(),gain=audioContext.createGain();
      const t=start+i*.13, duration=passed ? .12 : .22;
      osc.frequency.value=freq;osc.type=passed?'sine':'triangle';
      gain.gain.setValueAtTime(.0001,t);gain.gain.exponentialRampToValueAtTime(.09,t+.012);
      gain.gain.exponentialRampToValueAtTime(.0001,t+duration);
      osc.connect(gain);gain.connect(audioContext.destination);osc.start(t);osc.stop(t+duration);
      osc.onended=()=>{osc.disconnect();gain.disconnect();};
    });
  }
  if(!passed && window.speechSynthesis && window.SpeechSynthesisUtterance){
    const message=new SpeechSynthesisUtterance('Blind-spot missed. Please check over your shoulder — Toleh Belakang.');
    message.lang='en-MY';speechSynthesis.speak(message);
  }
}
if(page==='session'){audioLabel();document.addEventListener('click',unlockAudio,{once:true,capture:true});}
handle($('#enable-audio'),'click',()=>{
  audioEnabled=!audioEnabled;localStorage.setItem('jpj.audio',audioEnabled?'on':'muted');
  if(audioEnabled)unlockAudio();else window.speechSynthesis?.cancel();
  audioLabel();
});
function updateGauge(data){
  const target=data.target_angle??40, limit=data.hold_seconds??.4;
  const tracked=data.face && Number.isFinite(data.current_yaw) && Number.isFinite(data.yaw_base);
  const pointer=$('#yaw-pointer');
  if (pointer) pointer.hidden=!tracked;
  if(tracked && pointer){
    const position=Math.max(-50,Math.min(50,data.current_yaw-data.yaw_base));
    pointer.style.left=(50+position)+'%';
  }
  $('.yaw-track')?.style.setProperty('--zone',(50-target)+'%');
  const bar=$('#hold-progress'),passed=data.state==='compliant';
  if (bar) {
    bar.value=passed?1:Math.min(1,(data.hold_duration||0)/limit);
    bar.classList.toggle('passed',passed);
  }
  setText('#hold-value', (data.hold_duration||0).toFixed(2)+'s / '+limit.toFixed(2)+'s');
  // The worker can confirm a live image even before it tracks a face.
  if(Number.isInteger(data.camera_index) && data.state!=='starting' && (data.face||data.state==='uncalibrated') && !String(data.message).includes('No usable camera')){
    if(localStorage.getItem('jpj.camera')!==String(data.camera_index))localStorage.setItem('jpj.camera',String(data.camera_index));
  }
}
function angle(value){return typeof value==='number'?Math.round(value)+'°':'—';}
function telemetry(data){
  if(data.target_angle!=null){setText('#angle-label', data.target_angle+'°');setText('#hold-setting', data.hold_seconds+' s');}
  setText('#yaw-base', angle(data.yaw_base));setText('#yaw-current', angle(data.current_yaw));setText('#yaw-delta', angle(data.delta_yaw));setText('#hold', (data.hold_duration||0).toFixed(2)+'s');
  setText('#camera-state', data.state==='calibrating'?`Calibrating ${data.calibration_frames}/30`:data.face?'● Tracking face':data.state);
  setText('#live-status', data.message||data.state);
  $('#camera-box')?.classList.toggle('violation',data.state==='violation');$('#camera-box')?.classList.toggle('compliant',data.state==='compliant');
  updateGauge(data);playOutcome(data);
}
async function connectSession(id){
  sessionId=Number(id);sessionStorage.setItem('session',id);
  const info=await api(`/api/sessions/${id}`);
  if(info.ended_at){sessionStorage.removeItem('session');sessionId=null;return;}
  setProps('#camera-empty', {hidden: true});setProps('#video', {hidden: false});setProps('#video', {src: `/api/sessions/${id}/video`});
  setText('#angle-label', info.target_angle+'°');setText('#hold-setting', info.hold_seconds+' s');
  setProps('#scan', {disabled: true});setProps('#start-camera', {disabled: true});
  setText('#deductions', info.demerit_points);
  if(socket){socket.onclose=null;socket.close();}clearInterval(polling);socket=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/sessions/${id}`);
  socket.onmessage=event=>telemetry(JSON.parse(event.data));
  socket.onclose=()=>{if(sessionId) {clearInterval(polling);polling=setInterval(async()=>{try{telemetry(await api(`/api/sessions/${sessionId}/telemetry`));}catch(error){clearInterval(polling);notice(error.message,true);}},250);}};
}
handle($('#start-camera'),'click',async()=>{
  const checklist=Number(sessionStorage.getItem('checklist'));
  if(!checklist)throw new Error('Complete your pre-drive checklist first.');
  const camera=$('#camera-index');
  const result=await api('/api/sessions','POST',{checklist_id:checklist,camera_index:camera ? Number(camera.value) : null});
  sessionStorage.removeItem('checklist');await connectSession(result.id);
});
handle($('#calibrate'),'click',async()=>{if(!sessionId)throw new Error('Start the camera session first.');await api(`/api/sessions/${sessionId}/calibrate`,'POST');notice('Look straight ahead and keep still for 30 consecutive tracked frames.');});

handle($('#trigger'),'click',async()=>{if(!sessionId)throw new Error('Start and calibrate a session first.');await api(`/api/sessions/${sessionId}/trigger`,'POST',{maneuver:$('#maneuver')?.value,window_seconds:Number($('#window-seconds')?.value)});});
handle($('#end-session'),'click',async()=>{if(!sessionId)throw new Error('No active session.');if(!await confirmAction('End this training session and open its audit report?','End session'))return;const id=sessionId;await api(`/api/sessions/${id}/end`,'POST');sessionId=null;socket?.close();clearInterval(polling);sessionStorage.removeItem('session');location.href=`/report/${id}`;});
handle($('#demerit-buttons'),'click',async e=>{const button=e.target.closest?.('[data-demerit]');if(!button)return;if(!sessionId)throw new Error('Start a supervised session first.');const info=await api(`/api/sessions/${sessionId}/demerits`,'POST',{type_id:Number(button.dataset.demerit)});setText('#deductions', info.demerit_points);notice(info.mandatory_failure?'Mandatory failure recorded. This mock assessment is failed.':'Demerit recorded.');});
let currentReadiness;
const metricLabels=['Blind-spot compliance','Checklist completion','Recorded practice','Average supervised demerits'];
async function showReadiness(){
  const id=$('#student-select')?.value;if(!id)return;
  const result=await api(`/api/readiness/${id}`);if($('#student-select')?.value!==id)return;currentReadiness=result;
  const provisional=result.provisional_score!=null,display=provisional?result.provisional_score:result.score;
  setText('#score-title', provisional?'Provisional Practice Score':'Official JPJ readiness');
  setProps('#provisional-badge', {hidden: !provisional});setText('#provisional-badge', 'Provisional score — Complete 1 instructor-supervised session to unlock official exam booking');
  renderAnalytics(result);
  setText('#readiness-score', display.toFixed(1));$('#readiness-progress')?.style.setProperty('width', display+'%');
  setText('#gate-status', (result.eligible?'Eligible for booking':'More practice needed')+' · Booking threshold '+result.booking_gate+'%');
  setText('#breakdown', (provisional?'Practice component '+result.practice_component.toFixed(1):'Practical '+result.practical_score)+'% · Theory average '+(result.theory_score_avg===null?'Awaiting first mock':result.theory_score_avg.toFixed(1)+'%')+' · Theory pass estimate '+(result.theory_pass_estimate===null?'Awaiting first mock':percentLabel(result.theory_pass_estimate)));
  setProps('#book-exam', {disabled: !result.eligible||role!=='student'});
  setProps('#why-locked', {hidden: result.eligible});
  setHtml('#metrics', Object.values(result.metrics).map((value,i)=>`<div class="metric"><span>${metricLabels[i]}</span><strong>${value.toFixed(1)}${i<2?'%':i===2?' min':' pts'}</strong></div>`).join(''));
  const improvements=result.improvements.length?result.improvements:['Maintain consistent safe checks in every session.'];
  for (const selector of ['#improvements','#modal-improvements']) setHtml(selector, improvements.map(x=>`<li>${esc(x)}</li>`).join(''));
  setText('#model-explanation', result.explanation+' After a theory attempt, overall readiness uses 80% practical score and 20% average theory score.');
  setHtml('#coefficients', `<p class="muted">Method: ${esc(result.method)} · Intercept: ${result.intercept.toFixed(6)}</p>`+result.coefficients.map((value,i)=>`<div class="metric"><span>${metricLabels[i]} · coefficient</span><strong>${value.toFixed(6)}</strong></div>`).join('')+`<p class="muted">Weighted fallback score: ${result.fallback_score}%</p>`);
  const bookings=await api('/api/bookings');
  if($('#student-select')?.value!==id)return;
  const latest=bookings.find(b=>b.student_id===Number(id));
  setHtml('#bookings-list', latest?bookingCard(latest):'');
  if(latest && ['pending','approved'].includes(latest.status))setProps('#book-exam', {disabled: true});
}
handle($('#student-select'),'change',async()=>{if(page==='readiness')await showReadiness();});
handle($('#why-locked'),'click',()=>$('#gate-modal')?.showModal());
handle($('#book-exam'),'click',async()=>{if(!currentReadiness?.eligible){$('#gate-modal')?.showModal();return;}const input=fieldOf($('#booking-form'),'preferred_date');if(!input)return;input.min=malaysiaToday();$('#booking-modal')?.showModal();});
handle($('#profile-form'),'submit',async e=>{const data=formObject(e.target);delete data.email;await api('/api/profile','PATCH',data);fillForm(e.target,{current_password:'',new_password:''});notice('Profile saved.');});
async function showHistory(){
  const sessions=await api('/api/sessions');
  setHtml('#session-history', sessions.map(info=>`<article class="history-item" data-type="${info.instructor_id?'supervised':'independent'}" data-outcome="${esc(info.assessment_outcome)}"><div class="card-head"><h3>Session #${info.id} · ${info.instructor_id?'Supervised':'Independent'}</h3><a class="button" href="/report/${info.id}">View report ↗</a></div><div class="history-meta"><span>${date(info.started_at)}</span><span>${info.duration_minutes} min</span><span>${info.passes} passed / ${info.violations} missed</span><span>${info.demerit_points} demerit pts</span><span>${info.mandatory_failure?'MANDATORY FAILURE':info.ended_at?'Completed':'In progress'}</span></div><div class="snapshots">${info.events.filter(x=>x.snapshot_url).map(x=>`<a href="${esc(x.snapshot_url)}" target="_blank" rel="noopener"><img src="${esc(x.snapshot_url)}" alt="Violation at ${esc(date(x.completed_at))}"><small>${esc(date(x.completed_at))}</small></a>`).join('')}</div><div class="table-wrap"><table><thead><tr><th>TIME (MALAYSIA)</th><th>MANEUVER</th><th>RESULT</th><th>Max Delta Yaw</th></tr></thead><tbody>${info.events.map(x=>`<tr><td>${esc(date(x.triggered_at))}</td><td>${esc(x.maneuver)}</td><td>${esc(x.outcome)}</td><td>${x.max_delta.toFixed(1)}°</td></tr>`).join('')}</tbody></table></div></article>`).join('')||'<p class="empty">Your completed sessions and photo evidence will appear here.</p>');
  filterHistory();
}
let adminUsers=[];
async function admin(){
  const users=await api('/api/admin/users');adminUsers=users;
  setHtml('#admin-users', `<div class="table-wrap"><table><thead><tr><th>USER</th><th>ROLE</th><th>STATUS</th><th>ACTIONS</th></tr></thead><tbody>${users.map(x=>`<tr><td><strong>${esc(x.name)}</strong><br>${esc(x.email)}<br>${esc(x.student_id)}</td><td>${esc(x.role)}</td><td>${x.active?'Active':'Inactive'}</td><td><button data-edit="${x.id}">Edit</button><button data-delete="${x.id}" class="danger">Delete</button></td></tr>`).join('')}</tbody></table></div>`);

}
handle($('#create-user-form'),'submit',async e=>{await api('/api/admin/users','POST',formObject(e.target));e.target.reset();notice('Account created.');await admin();});
handle($('#admin-users'),'click',async e=>{
  const edit=e.target.closest?.('[data-edit]'), remove=e.target.closest?.('[data-delete]');
  if (edit) {
    const user=adminUsers.find(x=>x.id===Number(edit.dataset.edit)), form=$('#edit-user-form');
    const active=fieldOf(form,'active');
    if (!user || !active) return;
    fillForm(form,{id:user.id,name:user.name,email:user.email,license_class:user.license_class});
    active.checked=user.active;
    $('#edit-user-modal')?.showModal();
  }
  if(remove&&await confirmAction('Delete this account? Accounts with audit records must be deactivated instead.')){await api(`/api/admin/users/${remove.dataset.delete}`,'DELETE');await admin();}
});
handle($('#edit-user-form'),'submit',async e=>{const data=formObject(e.target),id=data.id;delete data.id;const active=fieldOf(e.target,'active');if(!active)return;data.active=active.checked;await api(`/api/admin/users/${id}`,'PATCH',data);$('#edit-user-modal')?.close();notice('Account updated. If you edited your own account, sign in again.');await admin();});
async function init(){
  const flash=sessionStorage.getItem('jpj.flash');
  if(flash){sessionStorage.removeItem('jpj.flash');notice(flash);}
  if(page==='bookings')await refreshBookings();
  if(page==='rookies')await roster();
  if(['checklist','readiness'].includes(page))await loadStudents();
  if(page==='readiness'){
    const requested=new URLSearchParams(location.search).get('student'),select=$('#student-select');
    if(requested && select && [...select.options].some(option=>option.value===requested))select.value=requested;
    await showReadiness();
  }
  if(page==='history')await showHistory();
  if(page==='admin')await admin();
  if(page==='profile'){const user=await api('/api/me');const form=$('#profile-form');fillForm(form,{name:user.name,email:user.email,student_id:user.student_id,license_class:user.license_class});setText('#assigned-instructor', user.assigned_instructor||'Not assigned');}
  if(page==='session'){
    const types=await api('/api/demerit-types');setHtml('#demerit-buttons', role==='instructor'?types.map(x=>`<button data-demerit="${x.id}" class="demerit-btn ${x.mandatory?'danger':''}">${esc(x.label)} <span style="float:right">${x.mandatory?'FAIL':'−'+x.points}</span></button>`).join(''):'<p class="muted">Demerits are available in supervised instructor sessions.</p>');
    const sessions=await api('/api/sessions');const active=sessions.find(x=>!x.ended_at);
    if(active)await connectSession(active.id);
    else if(localStorage.getItem('jpj.camera')!==null)await scanCameras(false);
  }
}

function malaysiaToday(){
  return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kuala_Lumpur',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
}
function bookingCard(b, review=false){
  const status={pending:'Pending Approval',approved:'Approved',rejected:'Rejected'}[b.status];
  const controls=review && role==='admin' && b.status==='pending' ?
    `<form data-review="${b.id}"><label>Scheduled exam date (for approval)<input type="date" name="scheduled_date" min="${malaysiaToday()}"></label><label>Reviewer notes<textarea name="reviewer_notes" maxlength="2000"></textarea></label><div class="control-row"><button name="decision" value="approved" class="primary">Approve</button><button name="decision" value="rejected" class="danger">Reject</button></div></form>`:'';
  return `<article class="booking-entry" data-status="${esc(b.status)}" data-learner="${esc(b.student_name)}"><h3>${esc(status)} · ${esc(b.student_name)}</h3><p>${esc(b.receipt_code)} · Preferred date: ${esc(b.preferred_date||'Not recorded')}<br>Scheduled date: ${esc(b.scheduled_date||'Awaiting scheduling')}<br>Reviewer notes: ${esc(b.reviewer_notes||'—')}</p><a class="button" href="/booking-receipt/${b.id}" target="_blank" rel="noopener">View / Print Mock Receipt ↗</a>${controls}</article>`;
}
async function refreshBookings(){
  const bookings=await api('/api/bookings');
  setHtml('#booking-directory', bookings.map(b=>bookingCard(b,true)).join('')||'<p>No booking requests yet.</p>');
  filterBookings();
}
handle($('#booking-form'),'submit',async event=>{
  await api('/api/bookings','POST',formObject(event.target));
  $('#booking-modal')?.close();notice('Booking request submitted for approval.');await showReadiness();
});
handle($('#booking-directory'),'submit',async event=>{
  const form=event.target,status=event.submitter?.value;
  if(!['approved','rejected'].includes(status))return;
  if(status==='approved'&&!fieldOf(form,'scheduled_date')?.value)throw new Error('Choose a scheduled date to approve.');
  if(status==='rejected'&&!await confirmAction('Reject this exam booking? The learner will see your notes.','Reject booking'))return;
  await api('/api/bookings/'+form.dataset.review,'PATCH',{status,scheduled_date:fieldOf(form,'scheduled_date')?.value||null,reviewer_notes:fieldOf(form,'reviewer_notes')?.value||''});
  notice('Booking '+status+'.');await refreshBookings();
});
function applyCardFilter(selector, matches) {
  const cards = document.querySelectorAll(selector);
  let visible = 0;
  for (const card of cards) {
    card.hidden = !matches(card.dataset);
    if (!card.hidden) visible++;
  }
  return [visible, cards.length];
}
function filterHistory() {
  const type = $('#history-type')?.value || 'all', outcome = $('#history-outcome')?.value || 'all';
  const [visible,total] = applyCardFilter('#session-history .history-item',
    row => (type === 'all' || row.type === type) && (outcome === 'all' || row.outcome === outcome));
  setText('#history-count', `Showing ${visible} of ${total} sessions`);
}
for (const selector of ['#history-type','#history-outcome']) handle($(selector), 'change', filterHistory);
function filterBookings() {
  const query = ($('#booking-search')?.value || '').trim().toLowerCase();
  const status = $('[data-status-filter][aria-pressed=true]')?.dataset.statusFilter || 'all';
  const [visible,total] = applyCardFilter('#booking-directory .booking-entry',
    row => (status === 'all' || row.status === status) && row.learner.toLowerCase().includes(query));
  setText('#booking-count', `Showing ${visible} of ${total} bookings`);
}
handle($('#booking-search'),'input',filterBookings);
for (const button of document.querySelectorAll('[data-status-filter]')) handle(button,'click',() => {
  for (const pill of document.querySelectorAll('[data-status-filter]')) pill.setAttribute('aria-pressed', String(pill === button));
  filterBookings();
});

document.addEventListener('DOMContentLoaded',()=>init().catch(error=>notice(error.message,true)));
