/* Local, dependency-free decision playback. Archived strings are always escaped. */
'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const pretty = value => JSON.stringify(value, null, 2);
const fmt = (value, digits = 0) => value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('en-US', {maximumFractionDigits:digits});
const seconds = value => value == null ? '—' : `${fmt(value, 1)}s`;
const money = value => value == null ? '—' : `$${fmt(value, 4)}`;
const rate = value => value == null ? '—' : Number(value).toFixed(2);
const shortModel = model => (model || 'unknown').split('/').pop();
const state = {runs:[], filtered:[], data:null, key:null, step:0, matches:[], request:0, loading:false, playing:null, searchText:[], filters:{}};
const filterKeys = ['track','model','map','status','effort','batch_name'];
let chartGeometry = null;

async function api(url, options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || response.statusText);
  return value;
}
function notice(messages, error=false) {
  $('notice').hidden = !messages.length;
  $('notice').classList.toggle('error', error);
  $('notice').innerHTML = messages.length ? `<details><summary>${esc(messages[0])}${messages.length > 1 ? ` · ${messages.length - 1} more notices` : ''}</summary>${messages.map(m=>`<div>${esc(m)}</div>`).join('')}</details>` : '';
}
function busy(value, label='') {
  state.loading = value;
  document.body.classList.toggle('loading', value);
  $('load-state').textContent = label || (value ? 'Loading trajectory…' : 'Offline data ready');
}
function statusClass(row) {
  return row.completed || row.status === 'completed' ? 'success' : /error|fail|crash/.test(row.status) ? 'error' : '';
}
function passes(row, omit=null) {
  if (!filterKeys.every(key=>key===omit || !state.filters[key] || row[key]===state.filters[key])) return false;
  const q = $('run-query').value.trim().toLowerCase();
  return !q || [row.run_id,row.id,row.map,row.model,row.track,row.batch,row.batch_name,row.attempt].join(' ').toLowerCase().includes(q);
}
function updateFilters() {
  for (const key of filterKeys) {
    const values = [...new Set(state.runs.filter(r=>passes(r,key)).map(r=>r[key]).filter(v=>v!=null))].sort();
    if (state.filters[key] && !values.includes(state.filters[key])) values.push(state.filters[key]);
    const label = key==='map' ? 'All maps' : key==='status' ? 'All outcomes' : 'All';
    $('filter-'+key).innerHTML = `<option value="">${label}</option>`+values.map(v=>`<option value="${esc(v)}">${esc(key==='model' ? shortModel(v) : v)}</option>`).join('');
    $('filter-'+key).value = state.filters[key] || '';
  }
  renderRunList();
}
function renderRunList() {
  const rows = state.runs.filter(r=>passes(r));
  const sort = $('sort').value;
  const numeric = row => sort==='progress' ? (row.progress_total ? row.progress_prefix / row.progress_total : -1) : sort==='decisions' ? row.decisions ?? -1 : row.game_seconds ?? -1;
  rows.sort((a,b)=>sort==='map' ? a.map.localeCompare(b.map)||a.model.localeCompare(b.model)||a.batch_name.localeCompare(b.batch_name)||a.attempt.localeCompare(b.attempt) : sort==='recent' ? String(b.created_at).localeCompare(String(a.created_at)) : numeric(b)-numeric(a));
  state.filtered = rows;
  $('run-count').textContent = `${rows.length} / ${state.runs.length} runs`;
  $('run-list').innerHTML = rows.length ? rows.map(r=>`<button class="run-item ${r.id===state.key?'active':''}" data-run="${esc(r.id)}" title="${esc(r.model+' · '+r.track+' · '+r.batch_name+' · '+r.attempt)}">
    ${r.thumbnail?`<img class="run-thumb" src="${esc(r.thumbnail)}" loading="lazy" alt="Map thumbnail">`:'<span class="run-thumb missing-thumb">◇</span>'}
    <div><strong>${esc(r.map)}</strong><small>${esc(shortModel(r.model))} · ${esc(r.track)}</small><small>${esc(r.effort)} · ${esc(r.attempt)}</small><div class="run-meta"><span class="${statusClass(r)==='success'?'good':'bad'}">${esc(r.status)}</span><span>${r.progress_prefix==null?'—':`${r.progress_prefix}/${r.progress_total}`} · ${fmt(r.decisions)} decisions</span></div></div></button>`).join('') : '<div class="empty">No matching trajectories<br>Adjust the filters and try again</div>';
}
function imageURL(index, mode=$('image-mode').value, historical=false) {
  return `/api/image/${encodeURIComponent(state.key)}/${index}?mode=${mode}${historical?'&historical=1':''}`;
}
function details(label, value, open=false) {
  return `<details ${open?'open':''}><summary>${esc(label)}</summary><pre>${esc(typeof value==='string'?value:pretty(value))}</pre></details>`;
}
function renderSummary() {
  const s = state.data.summary;
  const metric = (label,value,unit='')=>`<div class="metric"><span>${label}</span><strong>${value}</strong>${unit?`<small class="metric-detail">${unit}</small>`:''}</div>`;
  $('summary').innerHTML = `${s.thumbnail?`<img class="summary-thumb" src="${esc(s.thumbnail)}" alt="Map thumbnail" data-enlarge="${esc(s.thumbnail)}" data-caption="Map ${esc(s.map)}">`:''}
    <div class="summary-identity"><div class="summary-title"><h1>${esc(shortModel(s.model))}</h1><span class="badge ${statusClass(s)}">${esc(s.status)}</span></div><div class="subline map-identity" title="${esc(s.map+' · '+s.attempt)}">${esc(s.map)} · ${esc(s.attempt)}</div><div class="summary-bottom"><span class="subline" title="${esc(s.track+' / '+s.effort+' · '+s.batch_name+' · run '+(s.run_id||s.id))}"><b>${esc(s.track)} / ${esc(s.effort)}</b> · ${esc(s.batch_name)}</span><div class="summary-actions"><button id="same-map" title="Filter other runs on this map">Same map ↗</button><button id="run-metadata">Run metadata</button></div></div></div>
    <div class="summary-metrics">${metric('MILESTONES',s.progress_prefix==null?'—':`${s.progress_prefix}<small> / ${s.progress_total}</small>`,'best prefix')}${metric('Decisions',fmt(s.decisions),`${fmt(s.model_calls)} calls`)}${metric('Game time',seconds(s.game_seconds),`Wall ${seconds(s.wall_seconds)}`)}${metric('API time',seconds(s.api_seconds))}${metric('Cost',money(s.cost))}${metric('LIVES',fmt(s.lives))}</div>`;
  $('same-map').onclick = ()=>{
    state.filters={map:s.map}; $('run-query').value=''; updateFilters(); document.body.classList.remove('sidebar-hidden');
  };
  $('run-metadata').onclick = ()=>{
    let dialog = $('metadata-dialog');
    if (!dialog) { dialog=document.createElement('dialog'); dialog.id='metadata-dialog';document.body.append(dialog); }
    dialog.innerHTML=`<button class="dialog-close" id="metadata-close" aria-label="Close metadata">×</button><h2>Run metadata</h2>${details('Summary',s,true)}${details('Run start / prompt',state.data.run_start)}${details('Run end / stop reason',state.data.run_end)}${details('Model config',state.data.model_config)}${details('Manifest',state.data.manifest)}${details('Milestone definitions',state.data.milestones)}`;
    $('metadata-close').onclick=()=>dialog.close(); dialog.showModal();
  };
}
function updateURL(push=false) {
  const hash = `#run=${encodeURIComponent(state.key)}&step=${state.step+1}`;
  if(location.hash!==hash) history[push?'pushState':'replaceState'](null,'',hash);
}
async function selectRun(key, step=0, push=true) {
  stopPlay();
  const token = ++state.request;
  busy(true);
  try {
    const data = await api(`/api/run/${encodeURIComponent(key)}`);
    if (token!==state.request) return;
    state.data=data;state.key=key;state.step=0;
    state.searchText=data.frames.map(f=>JSON.stringify([f.output,f.memory_in,f.memory_out,f.actions,f.results,f.errors,f.observation.event_feedback]).toLowerCase());
    $('after-view').checked=false;
    $('memory-mode').value='output';
    $('frame-query').value='';state.matches=[];
    notice(data.warnings);
    renderSummary();renderRunList();renderMarkers();
    $('scrub').max=Math.max(0,data.frames.length-1);
    $('step-number').max=data.frames.length;
    busy(false,`${data.frames.length} observations · ${fmt(data.summary.decisions)} decisions`);
    if(data.frames.length) go(step,false);
    else {
      $('reasoning').innerHTML='<div class="empty">No observations recorded in this log</div>';
      $('memory').innerHTML='';$('execution').innerHTML='';$('scene-image').hidden=true;
      $('image-message').hidden=false;$('image-message').textContent='This trajectory has no archived observations';$('chart').innerHTML='';
      $('frame-ref').textContent='';$('frame-context').textContent='No archived input state';$('usage').textContent='';
      $('execution-count').textContent='';$('progress-label').textContent='';$('step-total').textContent='/ 0';
      $('step-number').value=1;$('scrub').value=0;chartGeometry=null;
      for(const id of ['first','prev','next','last']) $(id).disabled=true;
    }
    updateURL(push);
    const selected=$('run-list').querySelector('.active');
    if(selected) selected.scrollIntoView({block:'nearest'});
  } catch(error) { if(token===state.request) { busy(false,'Load failed');notice([error.message],true); } }
}
function go(index, writeURL=true) {
  if(!state.data || state.loading || !state.data.frames.length) return;
  state.step=Math.max(0,Math.min(state.data.frames.length-1,Math.round(index)||0));
  const frame=state.data.frames[state.step];
  $('scrub').value=state.step;$('step-number').value=state.step+1;$('step-total').textContent=`/ ${state.data.frames.length}`;
  $('frame-ref').textContent=`life ${frame.ref.life_id} · env ${frame.ref.env_step}`;
  $('frame-context').textContent=`${frame.has_decision?'Decision input':'Terminal / no subsequent decision'} · t ${seconds(frame.time)} · Current life ${fmt(frame.progress.current)} / best ${fmt(frame.progress.best)}`;
  const u=frame.usage;
  $('usage').textContent=`${u.calls} ${u.calls===1?'call':'calls'} · ${seconds(u.api_seconds)} · ${money(u.cost)}`;
  $('usage').title=`Input tokens: ${fmt(u.prompt_tokens)} · Output tokens: ${fmt(u.completion_tokens)} (reported usage for complete responses)`;
  renderScene();renderReasoning(frame);renderExecution(frame);renderMemory(frame);renderChart();updateMatchCount();
  $('first').disabled=$('prev').disabled=state.step===0;
  $('last').disabled=$('next').disabled=state.step===state.data.frames.length-1;
  if(writeURL) updateURL();
  for(const i of [state.step-1,state.step+1]) if(i>=0 && i<state.data.frames.length) { const img=new Image();img.src=imageURL(i); }
}
function renderScene() {
  const frame=state.data.frames[state.step];
  const index=$('after-view').checked ? frame.next : state.step;
  const image=$('scene-image'), message=$('image-message');
  if(index==null) { image.hidden=true;message.hidden=false;message.textContent='No subsequent archived RGB';return; }
  image.hidden=true;message.hidden=false;message.textContent='Loading image…';
  const src=imageURL(index);
  image.onload=()=>{image.hidden=false;message.hidden=true;};
  image.onerror=()=>{image.hidden=true;message.hidden=false;message.textContent=$('image-mode').value==='overlay'?'No public perception for this frame; switch to archived RGB':'This frame image is missing or unreadable';};
  image.src=src;
  image.alt=`${$('after-view').checked?'After action':'Input'} RGB · life ${state.data.frames[index].ref.life_id} · env ${state.data.frames[index].ref.env_step}`;
}
function renderReasoning(frame) {
  const out=frame.output;
  let html='';
  for(const [key,label] of [['observation','Model observation'],['reasoning','Reasoning'],['notes','Notes']]) {
    if(out[key]!=null) html+=`<div class="field-label">${label}</div><div class="prose ${key==='reasoning'?'reasoning-text':''}">${esc(typeof out[key]==='string'?out[key]:pretty(out[key]))}</div>`;
  }
  if(!html) html=`<div class="empty">${frame.has_decision?'No parsed observation / reasoning / notes':'Terminal observation; no subsequent model output'}</div>`;
  if(frame.errors.length) html+=details('Model errors / retries',frame.errors,true);
  html+=details(`Raw model responses (${frame.responses.length})`,frame.responses);
  html+=details('Input observation JSON',frame.observation);
  if(frame.reobservations.length) html+=details('Repeated observations of this frame',frame.reobservations);
  $('reasoning').innerHTML=html;
}
function actionList(record) {
  const value=record?.action;
  if(Array.isArray(value?.actions)) return value.actions;
  if(value?.name) return [value];
  return [];
}
function renderExecution(frame) {
  const records=frame.actions;
  const submitted=records.flatMap(actionList);
  const proposed=Array.isArray(frame.output.actions)?frame.output.actions:[];
  const actions=submitted.length?submitted:proposed;
  $('execution-count').textContent=`${actions.length} ${actions.length===1?'action':'actions'}${frame.flags.length?' · '+frame.flags.join(' / '):''}`;
  const feedback=frame.results.flatMap(r=>r.action_feedback?.last_actions||[]);
  const rawResults=frame.results.flatMap(r=>Array.isArray(r.result)?r.result:r.result?[r.result]:[]);
  let html=actions.map((action,i)=>{
    const execution=feedback[i]?.execution;
    const result=rawResults[i];
    const status=execution?.status||(result?.rejected?'rejected':result?.ok===false?'error':result?.ok===true?'completed':'No execution result recorded');
    const detail=execution?.detail||result?.reason||'';
    return `<div class="action-card"><div class="action-head"><code class="action-name">${i+1}. ${esc(action.name||'unparseable')}</code><code class="action-args">${esc(JSON.stringify(action.arguments||{}))}</code><span class="action-status ${/error|reject|fail/.test(status)?'badge error':'muted'}">${esc(status)}</span></div><div class="action-outcome"><span class="action-result ${/error|reject|fail/.test(status)?'failed':''}">${esc(detail)}</span>${execution?.timing?`<span class="action-timing muted">${seconds(execution.timing.start_game_time_seconds)} → ${seconds(execution.timing.end_game_time_seconds)}</span>`:''}</div></div>`;
  }).join('');
  if(!actions.length) html='<div class="empty">No action records available</div>';
  const parseErrors=records.filter(a=>a.parse_error).map(a=>a.parse_error);
  if(parseErrors.length) html+=details('Action parse errors',parseErrors,true);
  if(frame.events.length) {
    html+='<div class="field-label">Associated archived game events · analysis view</div>';
    html+=frame.events.map(e=>`<div class="event-row" title="${e.attribution==='nearest_observation_time'?'Approximately associated by observation time within the same life':'Associated by completed model call'}"><span class="event-time">${seconds(e.time)}</span><span class="event-pill">${esc(e.rank?`M${e.rank}`:e.type)}</span><span class="event-label">${esc(eventLabel(e))}${e.attribution==='nearest_observation_time'?' · approximate time association':''}</span></div>`).join('');
  }
  html+=details('Previous feedback included in this input', {action_feedback:frame.observation.action_feedback,event_feedback:frame.observation.event_feedback});
  if(frame.results.length) html+=details('Full execution records / pose trace',frame.results);
  $('execution').innerHTML=html;
}
function refIndex(ref) {
  return state.data.frames.findIndex(f=>f.ref.life_id===ref.life_id && f.ref.env_step===ref.env_step);
}
function memoryCard(item,change='',previous=null) {
  const index=refIndex(item), isCurrent=index===state.step;
  const src=index<0?'':imageURL(index,$('image-mode').value==='model'?'model':'raw',!isCurrent);
  const label=`life ${item.life_id} · env ${item.env_step}`;
  const noteChanged=previous && (previous.note||'')!==(item.note||'');
  return `<div class="memory-card ${change}">${src?`<img src="${esc(src)}" alt="Memory ${esc(label)}" loading="lazy" data-enlarge="${esc(src)}" data-caption="${esc(label+' · '+(item.note||''))}">`:'<div class="empty">Source image unavailable</div>'}<div>${change==='added'?'<span class="linked">+ Added</span> ':change==='removed'?'<span>− Removed</span> ':noteChanged?'<span class="linked">Note updated</span> ':''}<button data-jump="${index}" ${index<0?'disabled':''} title="Jump to source observation">${esc(label)} ↗</button>${noteChanged?`<div class="memory-note">Previous: ${esc(previous.note||'(empty)')}</div>`:''}${item.note?`<div class="memory-note">${esc(item.note)}</div>`:''}${item.camera_pose?details('Capture pose',item.camera_pose):''}</div></div>`;
}
function textDiff(before,after) {
  before=String(before||'');after=String(after||'');
  if(before===after) return `<div class="prose">${esc(after)||'(empty)'}</div><div class="memory-stats">Text unchanged</div>`;
  let prefix=0,suffix=0;
  while(prefix<Math.min(before.length,after.length) && before[prefix]===after[prefix]) prefix++;
  while(suffix<Math.min(before.length-prefix,after.length-prefix) && before[before.length-1-suffix]===after[after.length-1-suffix]) suffix++;
  const endBefore=before.length-suffix,endAfter=after.length-suffix;
  return `<div class="diff-line equal">${esc(after.slice(0,prefix))}</div>${endBefore>prefix?`<div class="diff-line remove">− ${esc(before.slice(prefix,endBefore))}</div>`:''}${endAfter>prefix?`<div class="diff-line add">＋ ${esc(after.slice(prefix,endAfter))}</div>`:''}<div class="diff-line equal">${esc(suffix?after.slice(-suffix):'')}</div>`;
}
function renderMemory(frame) {
  const mode=$('memory-mode').value;
  const memory=mode==='input'?frame.memory_in:frame.memory_out;
  let html='';
  if(memory==null) html='<div class="empty">Notebook state unavailable (disabled or unrecorded)</div>';
  else if(mode==='diff') {
    const before=frame.memory_in||{text:'',images:[]},after=frame.memory_out||{text:'',images:[]};
    html=textDiff(before.text,after.text);
    const key=i=>`${i.life_id}:${i.env_step}`,oldMap=new Map((before.images||[]).map(i=>[key(i),i]));
    const newMap=new Map((after.images||[]).map(i=>[key(i),i]));
    html+='<div class="memory-images">'+(before.images||[]).filter(i=>!newMap.has(key(i))).map(i=>memoryCard(i,'removed')).join('')+(after.images||[]).map(i=>memoryCard(i,oldMap.has(key(i))?'':'added',oldMap.get(key(i)))).join('')+'</div>';
  } else {
    html=`<div class="memory-stats">${mode==='input'?'Notebook supplied to this decision':'Notebook actually committed after this decision'} · ${(memory.text||'').length} characters · ${(memory.images||[]).length} images</div><div class="prose">${esc(memory.text||'(empty notebook)')}</div><div class="memory-images">${(memory.images||[]).map(i=>memoryCard(i)).join('')}</div>`;
  }
  if(frame.memory_updates.length) html+=details('Memory update and validation / repair report',frame.memory_updates);
  $('memory').innerHTML=html;
}
function eventLabel(e) {
  if(e.rank) {
    const milestone=state.data.milestones.find(m=>m.rank===e.rank);
    return typeof milestone?.label==='string'?milestone.label:pretty(milestone?.label||`Milestone ${e.rank}`);
  }
  return [e.raw.device,e.raw.trigger_entity,e.raw.trigger_function || e.raw.reason || e.raw.event_name || e.type].filter(Boolean).join(' · ');
}
function renderMarkers() {
  const length=state.data.frames.length;
  $('timeline-markers').innerHTML=state.data.frames.filter(f=>f.flags.length).map(f=>`<button class="timeline-mark ${esc(f.flags[0])}" style="left:${length>1?100*f.index/(length-1):0}%" data-jump="${f.index}" title="Frame ${f.index+1} · ${esc(f.flags.join(', '))}" aria-label="Jump to events at frame ${f.index+1}"></button>`).join('');
}
function curveDecision(point) {
  const event=state.data.events.find(e=>e.time===point.time && e.life===point.life && e.rank!=null);
  if(event?.frame!=null) return event.frame+1;
  const frame=state.data.frames.find(f=>f.ref.life_id===point.life);
  return frame?frame.index+1:1;
}
function renderChart() {
  if(!state.data?.frames.length) return;
  const data=state.data, frames=data.frames, axis=$('chart-axis').value, frame=frames[state.step];
  const timeMode=axis==='time', xMin=timeMode?0:1;
  const knownTimes=frames.map(f=>f.time).filter(t=>t!=null);
  const xMax=timeMode?Math.max(1,...knownTimes,data.summary.game_seconds||0,...data.curve.map(p=>p.time||0),...Object.values(data.coverage||{}).flatMap(s=>s.points.map(p=>p.time||0))):Math.max(2,frames.length);
  const total=data.summary.progress_total, yMax=Math.max(1,total||1), left=36,right=948,top=9,bottom=97;
  const X=x=>left+(x-xMin)/(xMax-xMin)*(right-left),Y=y=>bottom-(y/yMax)*(bottom-top),R=y=>bottom-y*(bottom-top);
  const coverageSeries=[];
  for(const [kind,color] of [['seen','#477dc5'],['trigger','#9b66b2']]) {
    const series=data.coverage?.[kind], value=frame.coverage?.[kind];
    const lowerBound=series?.untimed_hit_count>0;
    $('show-'+kind).disabled=!series?.total;
    $(kind+'-label').textContent=`${kind==='seen'?'Seen':'Trigger'} ${lowerBound?'≥':''}${rate(value?.rate)}`;
    $(kind+'-label').parentElement.title=`Right axis 0–1: ${kind==='seen'?'Distinct annotated entities seen / total annotated entities':'Distinct triggered (entity, output) pairs / total annotated pairs'}. At input ${fmt(value?.count)}/${fmt(series?.total)}, final ${rate(series?.rate)}${lowerBound?'; first-hit times missing; curve is a known lower bound':''}`;
    if(series?.total && $('show-'+kind).checked) coverageSeries.push({...series,kind,color,points:series.points.filter(p=>timeMode||p.life==null||p.frame!=null).map(p=>({...p,x:timeMode?p.time:p.life==null?1:p.frame+1}))});
  }
  let svg='';
  const ticks=yMax<=6?Array.from({length:yMax+1},(_,i)=>i):[0,Math.round(yMax/2),yMax];
  for(const tick of ticks) svg+=`<line x1="${left}" x2="${right}" y1="${Y(tick)}" y2="${Y(tick)}" stroke="#e8edeb"/><text x="26" y="${Y(tick)+3}" text-anchor="end">${tick}</text>`;
  for(let i=0;i<=5;i++) { const val=xMin+(xMax-xMin)*i/5;svg+=`<text x="${X(val)}" y="114" text-anchor="middle">${timeMode?fmt(val,1)+'s':Math.round(val)}</text>`; }
  if(coverageSeries.length) {
    svg+=`<line x1="${right}" x2="${right}" y1="${top}" y2="${bottom}" stroke="#d9deea"/>`;
    for(const tick of [0,0.5,1]) svg+=`<text class="rate-axis" x="${right+8}" y="${R(tick)+4}">${tick}</text>`;
  }
  const points=data.curve.filter(p=>p.time!=null).map(p=>({...p,x:timeMode?p.time:curveDecision(p)}));
  function path(field) {
    if(!points.length) return '';
    let result=`M${X(xMin)},${Y(0)}`;
    for(const p of points) result+=`H${X(p.x)}V${Y(p[field])}`;
    return result+`H${X(xMax)}`;
  }
  if(total!=null && points.length) {
    svg+=`<path d="${path('current')}" fill="none" stroke="#16877f" stroke-width="2"/><path d="${path('best')}" fill="none" stroke="#d98b36" stroke-width="2" stroke-dasharray="5 3"/>`;
  } else svg+=`<text x="500" y="53" text-anchor="middle">${total==null?'Event data unavailable; progress unknown':'No milestone achievement events'}</text>`;
  for(const series of coverageSeries) {
    let d=`M${X(xMin)},${R(0)}`;
    for(const p of series.points) d+=`H${X(p.x)}V${R(p.rate)}`;
    d+=`H${X(xMax)}`;
    svg+=`<path data-series="${series.kind}" d="${d}" fill="none" stroke="${series.color}" stroke-width="2.2" ${series.kind==='trigger'?'stroke-dasharray="4 3"':''}/>`;
  }
  const important=data.events.filter(e=>e.rank!=null||/death|terminal|complete/.test(e.type));
  for(const e of important) {
    const value=timeMode?e.time:e.frame==null?null:e.frame+1;
    if(value==null) continue;
    const color=e.rank?'#d98b36':'#c95a55';
    svg+=`<circle cx="${X(value)}" cy="${e.rank?Y(e.rank):bottom-3}" r="3" fill="${color}"><title>${esc(`${seconds(e.time)} · life ${e.life} · ${eventLabel(e)}`)}</title></circle>`;
  }
  const value=timeMode?frame.time:state.step+1;
  if(value!=null) svg+=`<line x1="${X(value)}" x2="${X(value)}" y1="${top}" y2="${bottom}" stroke="#304f59" stroke-width="1.2"/><circle cx="${X(value)}" cy="${top}" r="3" fill="#304f59"/>`;
  $('chart').innerHTML=svg;
  $('progress-label').textContent=`At input ${fmt(frame.progress.current)} / best ${fmt(frame.progress.best)} · total ${total??'unknown'} milestones`;
  chartGeometry={X,xMin,xMax,left,right,timeMode,important,coverageSeries};
}
function chartCoverageLabel(value) {
  return chartGeometry.coverageSeries.map(series=>{
    const arrived=series.points.filter(p=>p.x<=value), point=arrived[arrived.length-1];
    return ` · ${series.kind==='seen'?'Seen':'Trigger'} ${series.untimed_hit_count?'≥':''}${rate(point?.rate)} (${fmt(point?.count)}/${series.total})`;
  }).join('');
}
function chartTarget(event) {
  if(!chartGeometry) return null;
  const rect=$('chart').getBoundingClientRect(),px=(event.clientX-rect.left)/rect.width*1000;
  const g=chartGeometry,value=Math.max(g.xMin,Math.min(g.xMax,g.xMin+(px-g.left)/(g.right-g.left)*(g.xMax-g.xMin)));
  const near=g.important.filter(e=>(g.timeMode?e.time:e.frame)==null?false:true).map(e=>({e,dist:Math.abs(g.X(g.timeMode?e.time:e.frame+1)-px)})).sort((a,b)=>a.dist-b.dist)[0];
  if(near && near.dist<9) return {index:near.e.frame, label:`${seconds(near.e.time)} · life ${near.e.life} · ${eventLabel(near.e)}${chartCoverageLabel(g.timeMode?near.e.time:near.e.frame+1)}`,px};
  let index;
  if(g.timeMode) {
    index=state.data.frames.reduce((best,f,i)=>f.time!=null && f.time<=value?i:best,0);
  } else index=Math.max(0,Math.min(state.data.frames.length-1,Math.round(value)-1));
  return {index,label:`Frame ${index+1} · ${g.timeMode?'Chart time '+seconds(value):'t '+seconds(state.data.frames[index].time)}${chartCoverageLabel(value)}`,px};
}
function search() {
  const q=$('frame-query').value.trim().toLowerCase();
  state.matches=q?state.searchText.flatMap((text,i)=>text.includes(q)?[i]:[]):[];
  updateMatchCount();
}
function updateMatchCount() {
  const q=$('frame-query').value.trim();
  const pos=state.matches.indexOf(state.step);
  $('search-count').textContent=q?`${pos>=0?pos+1:'—'} / ${state.matches.length} matches`:'';
}
function nextMatch(direction) {
  search();
  if(!state.matches.length) return;
  const list=direction>0?state.matches:[...state.matches].reverse();
  const index=list.find(i=>direction>0?i>state.step:i<state.step)??list[0];
  go(index);
}
function nextEvent(direction) {
  if(!state.data) return;
  const kind=$('event-kind').value;
  const indices=state.data.frames.filter(f=>kind==='all'?f.flags.length:f.flags.includes(kind)).map(f=>f.index);
  const list=direction>0?indices:[...indices].reverse();
  const target=list.find(i=>direction>0?i>state.step:i<state.step);
  if(target!=null) go(target);
  else $('load-state').textContent=`No matching events ${direction>0?'after':'before'} this state`;
}
function stopPlay() { if(state.playing) clearInterval(state.playing);state.playing=null;$('play').textContent='▶'; }
function play() {
  if(state.playing) { stopPlay();return; }
  if(!state.data?.frames.length || state.loading) return;
  if(state.step>=state.data.frames.length-1) go(0);
  $('play').textContent='Ⅱ';
  state.playing=setInterval(()=>{ if(state.step>=state.data.frames.length-1) stopPlay();else go(state.step+1); },Number($('speed').value));
}
function enlarge(src,caption='') { $('large-image').src=src;$('large-caption').textContent=caption;$('image-dialog').showModal(); }
function parseHash() { const p=new URLSearchParams(location.hash.slice(1));return {key:p.get('run'),step:Math.max(0,(Number(p.get('step'))||1)-1)}; }
async function refresh(initial=false) {
  $('refresh').disabled=true;stopPlay();
  try {
    const payload=await api(initial?'/api/index':'/api/refresh',initial?{}:{method:'POST'});
    state.runs=payload.runs;updateFilters();
    $('run-count').title=payload.include_abnormal?'Includes abnormal and unfinished attempts':`Normally terminated runs only; ${payload.excluded_runs || 0} abnormal or unfinished attempts skipped`;
    $('data-location').textContent=`Data directory: ${payload.data_root}`;
    const hash=parseHash(),key=hash.key||state.key||state.runs[0]?.id;
    if(key && state.runs.some(r=>r.id===key)) await selectRun(key,hash.step,false);
    else if(key) { busy(false,'Requested run not found');notice(['The linked run is not in this index. Select a trajectory from the sidebar.']); }
    else { busy(false,'No runs found');$('summary').innerHTML='<div class="empty">No trajectories available in data/run_data</div>'; }
    if(payload.warnings.length) notice([...(state.data?.warnings||[]),...payload.warnings]);
  } catch(error) { busy(false,'Load failed');notice([error.message],true); }
  finally { $('refresh').disabled=false; }
}

for(const key of filterKeys) $('filter-'+key).onchange=e=>{state.filters[key]=e.target.value;updateFilters();};
$('run-query').oninput=updateFilters;$('sort').onchange=renderRunList;
$('clear-filters').onclick=()=>{state.filters={};$('run-query').value='';updateFilters();};
$('run-list').onclick=e=>{const item=e.target.closest('[data-run]');if(item) selectRun(item.dataset.run);};
$('refresh').onclick=()=>refresh();
$('sidebar-toggle').onclick=()=>document.body.classList.toggle('sidebar-hidden');
$('prev').onclick=()=>go(state.step-1);$('next').onclick=()=>go(state.step+1);
$('first').onclick=()=>go(0);$('last').onclick=()=>go((state.data?.frames.length||1)-1);
$('scrub').oninput=e=>go(Number(e.target.value));
$('step-number').onchange=e=>go(Number(e.target.value)-1);
$('play').onclick=play;$('speed').onchange=()=>{if(state.playing){stopPlay();play();}};
$('image-mode').onchange=()=>{if(state.data?.frames.length){renderScene();renderMemory(state.data.frames[state.step]);}};
$('after-view').onchange=()=>state.data?.frames.length&&renderScene();
$('memory-mode').onchange=()=>state.data?.frames.length&&renderMemory(state.data.frames[state.step]);
$('chart-axis').onchange=renderChart;
for(const kind of ['seen','trigger']) $('show-'+kind).onchange=renderChart;
$('frame-query').oninput=search;$('frame-query').onkeydown=e=>{if(e.key==='Enter'){nextMatch(e.shiftKey?-1:1);e.preventDefault();}};
$('search-prev').onclick=()=>nextMatch(-1);$('search-next').onclick=()=>nextMatch(1);
$('event-prev').onclick=()=>nextEvent(-1);$('event-next').onclick=()=>nextEvent(1);
$('chart').onclick=e=>{const target=chartTarget(e);if(target?.index!=null) go(target.index);};
$('chart').onmousemove=e=>{
  const target=chartTarget(e),tip=$('chart-tooltip');if(!target) return;
  tip.hidden=false;tip.textContent=target.label;tip.style.left=`${Math.max(0,Math.min(65,target.px/10))}%`;
};
$('chart').onmouseleave=()=>{$('chart-tooltip').hidden=true;};
$('zoom').onclick=()=>{if(!$('scene-image').hidden) enlarge($('scene-image').src,$('scene-image').alt);};
$('scene-image').onclick=$('zoom').onclick;
$('image-close').onclick=()=>$('image-dialog').close();
$('help-open').onclick=()=>$('help-dialog').showModal();$('help-close').onclick=()=>$('help-dialog').close();
$('copy-link').onclick=async()=>{try{await navigator.clipboard.writeText(location.href);$('load-state').textContent='State link copied';}catch{$('load-state').textContent='Copy the link from the browser address bar';}};
document.addEventListener('click',e=>{
  const jump=e.target.closest('[data-jump]');if(jump && Number(jump.dataset.jump)>=0) go(Number(jump.dataset.jump));
  const image=e.target.closest('[data-enlarge]');if(image) enlarge(image.dataset.enlarge,image.dataset.caption);
});
document.addEventListener('error',e=>{
  if(e.target.tagName==='IMG' && e.target.id!=='scene-image') {
    e.target.alt='Missing image';e.target.style.opacity='.35';
  }
},true);
document.addEventListener('keydown',e=>{
  if(document.querySelector('dialog[open]') || ['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName) || e.target.isContentEditable) return;
  if(e.key==='ArrowLeft'||e.key==='ArrowRight') { e.preventDefault();stopPlay();go(state.step+(e.key==='ArrowRight'?1:-1)*(e.shiftKey?10:1)); }
  else if(e.key==='Home'||e.key==='End') {e.preventDefault();go(e.key==='Home'?0:(state.data?.frames.length||1)-1);}
  else if(e.code==='Space'){e.preventDefault();play();}
  else if(e.key==='/'){e.preventDefault();$('frame-query').focus();}
});
window.addEventListener('popstate',()=>{const hash=parseHash();if(hash.key && hash.key!==state.key) selectRun(hash.key,hash.step,false);else go(hash.step,false);});
if(innerWidth<950) document.body.classList.add('sidebar-hidden');
refresh(true);
