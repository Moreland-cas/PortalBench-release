const $=id=>document.getElementById(id); let selected=null, imageKey='', frameRef='';
async function req(url,opt={}){const r=await fetch(url,{cache:'no-store',headers:{'Content-Type':'application/json'},...opt});const b=await r.json();if(!r.ok)throw Error(b.error||r.status);return b;}
function pretty(v){return v==null?'--':JSON.stringify(v,null,2)}
function renderCatalog(items) {
  $('catalog').replaceChildren();
  for (const [category, label] of [['egocentric', '非 Grounded(Egocentric)'], ['grounded', 'Grounded']]) {
    const actions = items.filter(item => item.category === category);
    if (!actions.length) continue;
    const section = document.createElement('section');
    section.className = 'action-group';
    const heading = document.createElement('h3');
    heading.textContent = label;
    section.appendChild(heading);
    actions.forEach(item => {
      const b = document.createElement('button');
      b.className = 'action-choice';
      b.textContent = item.name;
      b.onclick = () => {
        selected = item;
        $('args').value = pretty({});
        document.querySelectorAll('.action-choice').forEach(x => x.classList.remove('selected'));
        b.classList.add('selected');
      };
      section.appendChild(b);
    });
    $('catalog').appendChild(section);
  }
}
async function refresh(){try{const s=await req('/api/state');frameRef=s.observation?.frame_ref||'';$('phaseBadge').textContent=s.busy||s.phase;$('phaseBadge').className=`badge ${s.completed?'ok':s.timed_out||s.stopped?'bad':''}`;const {action_feedback,pose_trace,last_actions,...observation}=s.observation||{};$('obs').textContent=pretty(observation);$('execute').disabled=!!s.busy||!!s.read_only||s.phase!=='observation_ready';$('stopRun').disabled=!!s.read_only;if(s.observation?.image_available){const k=`${s.env_step}:${s.agent_step}`;if(k!==imageKey){const r=await fetch('/api/observation-image?v='+k);const u=URL.createObjectURL(await r.blob());$('observationImage').src=u;$('observationImage').hidden=false;$('placeholder').hidden=true;imageKey=k;}}}catch(e){$('error').hidden=false;$('error').textContent=e.message;}setTimeout(refresh,700)}
async function execute(){
  if(!selected)return;
  $('error').hidden=true;
  try{
    const args=JSON.parse($('args').value||'{}');
    const executedFrameRef=frameRef;
    const s=await req('/api/execute-selected',{method:'POST',body:JSON.stringify({frame_ref:executedFrameRef,actions:[{name:selected.name,arguments:args}]})});
    const records=await req('/api/history');
    const result=records.filter(record=>record.type==='action_result'&&record.frame_ref?.life_id===executedFrameRef.life_id&&record.frame_ref?.env_step===executedFrameRef.env_step).at(-1);
    $('result').textContent=pretty(result?.action_feedback||result?.feedback||s.summary||s);
  }catch(e){$('error').hidden=false;$('error').textContent=e.message;}
}
$('execute').onclick=execute;$('stopRun').onclick=async()=>{if(confirm('Stop this run?'))await req('/api/stop',{method:'POST'});};req('/api/action-catalog').then(renderCatalog);refresh();
