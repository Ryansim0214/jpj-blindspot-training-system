'use strict';
for (const button of document.querySelectorAll('[data-demo]')) {
  handle(button,'click',()=>{
    const role=button.dataset.demo;
    fillForm($('#auth-form'), {email:role+'@jpj.local', password:role[0].toUpperCase()+role.slice(1)+'123!'});
  });
}
function options(values, selected) {
  return values.map(([value,label])=>`<option value="${esc(value)}" ${String(value)===String(selected)?'selected':''}>${esc(label)}</option>`).join('');
}
const pairs=values=>values.map(value=>[value,value]);
function selectField(label,name,values,value) {
  return `<label>${esc(label)}<select name="${esc(name)}">${options(values,value)}</select></label>`;
}
function field(label,name,value,type='text',attrs='required') {
  return `<label>${esc(label)}<input name="${esc(name)}" type="${type}" value="${esc(value)}" ${attrs}></label>`;
}
async function scanCameras(manual=true){
  const selector = $('#camera-index');
  if (!selector) return;
  const result=await api('/api/cameras');
  if(!result.cameras.length){if(manual)notice(result.message,'warning');return;}
  const configured = Number(selector.dataset.default || 0);
  const remembered = localStorage.getItem('jpj.camera');
  const preferred = configured || (remembered === null ? 0 : Number(remembered));
  const selected = result.cameras.some(camera => camera.index === preferred) ? preferred : result.cameras[0].index;
  selector.innerHTML = options(result.cameras.map(camera=>[camera.index,camera.label]),selected);
  if(manual)notice('Scan complete. Select a camera.','info');
}
handle($('#scan'),'click',()=>scanCameras());
handle($('#switch-camera'),'click',async()=>{
  if(!sessionId){notice('The selected camera will open when you start.');return;}
  const select=$('#camera-index');
  if(!select)return;
  await api('/api/sessions/'+sessionId+'/camera','POST',{index:Number(select.value)});
  await connectSession(sessionId);
  notice('Camera switched. Calibrate your baseline again.');
});
function showTheoryProgress(result) {
  setHtml('#progress', `<p>${result.attempts} completed · Estimated theory pass probability: <strong>${result.probability===null?'Awaiting first test':percentLabel(result.probability)}</strong></p>`+
    Object.entries(result.categories).map(([key,row])=>`<div class="metric"><span>${esc(key)} ${key===result.weakest_category?'<strong> · Most mistakes</strong>':''}</span><span>${row.total?row.accuracy+'%':'No answers'} · ${row.mistakes} mistakes</span></div>`).join(''));
}
let ticket;
handle($('#quiz-start'),'click',async()=>{
  if (!$('#quiz')) return;
  ticket=await api('/api/theory/start','POST');
  setProps('#quiz-start', {disabled: true});
  $('#review')?.replaceChildren();
  setHtml('#quiz', ticket.questions.map((q,i)=>`<fieldset class="quiz-item"><legend>${i+1}. ${esc(q.question_text)}</legend>${['A','B','C','D'].map(key=>`<label><input required type="radio" name="${q.id}" value="${key}">${esc(q['option_'+key.toLowerCase()])}</label>`).join('')}</fieldset>`).join('')+'<button class="primary">Submit answers</button>');
});
handle($('#quiz'),'submit',async e=>{
  if (!ticket) return;
  const result=await api('/api/theory/submit','POST',{token:ticket.token,answers:formObject(e.target)});
  $('#quiz')?.replaceChildren();setProps('#quiz-start', {disabled: false});
  setHtml('#review', `<h2>${result.correct} / ${result.total} — ${result.percent.toFixed(1)}% · ${result.passed?'Passed':'Keep practising'}</h2>`+
    result.review.map(r=>`<article><strong>${esc(r.question)}</strong><p>Your answer: ${esc(r.selected)}<br>Correct answer: ${esc(r.correct)}<br>${esc(r.explanation)}</p></article>`).join(''));
  showTheoryProgress(result.progress);
});
const base='/api/staff/';
async function standardsPanel(panel) {
  const settings=await api(base+'standards');
  const definitions=[['Target yaw (°)','target_angle',30,50,1],['Minimum hold (seconds)','hold_seconds',.2,1,.01],['Hysteresis margin (°)','margin',0,20,.1],['Check window (seconds)','window_seconds',2,15,.1],['Mock question count','quiz_count',1,100,1],['Theory pass mark (%)','pass_percent',1,100,.1],['Booking threshold (%)','booking_gate',1,100,.1]];
  panel.innerHTML='<h2>Assessment standards</h2><form id="standards-form">'+definitions.map(([label,key,min,max,step])=>field(label,key,settings[key],'number',`required min="${min}" max="${max}" step="${step}"`)).join('')+'<h3>Demerit point weights</h3>'+settings.demerits.map(d=>field(d.label,'weight'+d.id,d.points,'number','required min="0" max="100"')).join('')+'<button class="primary">Save standards</button></form>';
  handle($('#standards-form'),'submit',async e=>{
    const data={weights:{}};
    for(const [key,value] of new FormData(e.target)) {
      if(key.startsWith('weight')) data.weights[key.slice(6)]=Number(value);
      else data[key]=Number(value);
    }
    await api(base+'standards','PUT',data);notice('Assessment standards saved.');
  });
}
async function studentPanel(panel) {
  const data=await api(base+'students');
  if(!data.students.length){panel.textContent='No learners registered.';return;}
  panel.innerHTML='<h2>Student exam details</h2>'+selectField('Learner','learner',data.students.map(s=>[s.id,s.name]),data.students[0].id)+'<form id="exam-form"></form>';
  const selector=panel.querySelector('[name=learner]'),form=$('#exam-form');
  if (!selector || !form) return;
  const statuses=pairs(['Unscheduled','Scheduled','Passed','Failed']);
  function load(){
    const s=data.students.find(s=>s.id===Number(selector.value));
    if (!s) return;
    form.innerHTML='<p><a href="/readiness-prediction?student='+s.id+'">Review readiness charts →</a></p>'+selectField('License class','license_class',pairs(['D','DA']),s.license_class)+field('Scheduled exam date','exam_date',s.exam_date,'date','')+selectField('Theory exam status','theory_status',statuses,s.theory_status)+selectField('Practical exam status','practical_status',statuses,s.practical_status)+selectField('Assigned instructor','instructor_id',[['','Unassigned'],...data.instructors.map(i=>[i.id,i.name])],s.instructor_id??'')+'<label>Instructor remarks<textarea name="remarks" maxlength="2000">'+esc(s.remarks)+'</textarea></label><button class="primary">Save learner details</button>';
  }
  load();selector.onchange=load;
  handle(form,'submit',async e=>{
    const edit=formObject(form);
    edit.exam_date=edit.exam_date||null;edit.instructor_id=Number(edit.instructor_id)||null;
    const savedId=Number(selector.value);
    await api(base+'students/'+savedId,'PUT',edit);
    const record=data.students.find(s=>s.id===savedId);
    if (record) Object.assign(record,edit);
    localStorage.setItem('jpj.roster-updated', String(Date.now()));
    notice('Learner exam details saved.');
  });
}
let filterAdminQuestions;
function filterQuestions() {
  const search = ($('#question-search')?.value || '').trim().toLowerCase();
  const category = $('#question-category')?.value || '';
  function matches(topic, stem, explanation) {
    return (!category || category === topic) && (stem + ' ' + explanation).toLowerCase().includes(search);
  }
  if (filterAdminQuestions) {
    filterAdminQuestions(matches, Boolean(search || category));
    return;
  }
  let shown = 0, total = 0;
  const topics = new Set();
  for (const group of document.querySelectorAll('[data-bank-category]')) {
    let count = 0;
    for (const question of group.querySelectorAll('[data-question]')) {
      const stem = question.querySelector('summary')?.textContent || '';
      const explanation = question.querySelector('[data-explanation]')?.textContent || '';
      question.hidden = !matches(group.dataset.bankCategory, stem, explanation);
      if (!question.hidden) count++;
      total++;
    }
    group.hidden = count === 0;
    if (count) topics.add(group.dataset.bankCategory);
    shown += count;
  }
  for (const link of document.querySelectorAll('[data-bank-link]')) link.hidden = !topics.has(link.dataset.bankLink);
  setText('#question-count', `Showing ${shown} of ${total} questions`);
}
handle($('#question-search'),'input',filterQuestions);
handle($('#question-category'),'change',filterQuestions);

async function bankPanel(panel) {
  const bank=await api(base+'questions');
  panel.innerHTML='<h2>Undang question bank</h2>'+selectField('Question','qid',[['','Create a question'],...bank.questions.map(q=>[q.id,q.question_text])],'')+'<div id="question-hits"></div><p id="editing-question" class="fine"></p><form id="question-form"></form>';
  const select=panel.querySelector('[name=qid]'), form=$('#question-form');
  if (!select || !form) return;
  let editingId = '';
  filterAdminQuestions = (matches, filtering) => {
    const rows=bank.questions.filter(q=>matches(q.category,q.question_text,q.explanation));
    select.innerHTML=options([['','Create a question'],...rows.map(q=>[q.id,q.question_text])],editingId);
    if (editingId && !rows.some(q=>String(q.id)===editingId)) select.selectedIndex=-1;
    setText('#question-count',`Showing ${rows.length} of ${bank.questions.length} questions`);
    setHtml('#question-hits', filtering ? rows.map(q=>`<button type="button" class="question-hit" data-question-id="${q.id}">${esc(q.question_text)}</button>`).join('') : '');
  };
  function load() {
    editingId=select.value;
    const q=bank.questions.find(q=>q.id===Number(editingId))||{is_active:true};
    setText('#editing-question',q.id?'Editing question #'+q.id:'Create a question');
    form.innerHTML=selectField('Category','category',pairs(bank.categories),q.category)+field('Question','question_text',q.question_text)+['a','b','c','d'].map(k=>field('Option '+k.toUpperCase(),'option_'+k,q['option_'+k])).join('')+selectField('Correct option','correct_option',pairs(['A','B','C','D']),q.correct_option)+field('Explanation','explanation',q.explanation)+selectField('Difficulty','difficulty',pairs(['easy','medium','hard']),q.difficulty)+'<label><input type="checkbox" name="is_active" '+(q.is_active?'checked':'')+'> Active in mock tests</label><button class="primary">Save question</button> '+(q.id?'<button type="button" id="delete-q">Delete question</button>':'');
    handle($('#delete-q'),'click',async()=>{if(await confirmAction('Delete this question from the bank?', 'Delete question')){await api(base+'questions/'+q.id,'DELETE');await bankPanel(panel);}});
  }
  select.onchange=load;
  handle($('#question-hits'),'click',event=>{
    const button=event.target.closest?.('[data-question-id]');
    if (!button) return;
    select.value=button.dataset.questionId;
    load();
  });
  filterQuestions();
  load();
  handle(form,'submit',async()=>{
    const data=formObject(form);data.is_active=fieldOf(form,'is_active')?.checked ?? false;
    await api(base+'questions'+(editingId?'/'+editingId:''),editingId?'PUT':'POST',data);
    await bankPanel(panel);notice('Question saved.');
  });
}
async function assessmentInit(){
  const editor = $('#staff-panel');
  if (editor) {
    const render = {students: studentPanel, standards: standardsPanel, questions: bankPanel};
    await render[page]?.(editor);
  }
  if (page === 'questions' && !editor) filterQuestions();
  if(page==='theory'||page==='session'){
    const defaults=await api('/api/session-defaults');
    if(page==='theory'){
      setText('#quiz-start', 'Start '+defaults.quiz_count+'-Question Mock Test');
      showTheoryProgress(await api('/api/theory/progress'));
    }else{
      setText('#angle-label', defaults.target_angle+'°');setText('#hold-setting', defaults.hold_seconds+' s');setProps('#window-seconds', {value: defaults.window_seconds});
    }
  }
}
assessmentInit().catch(error=>notice(error.message,true));
