const $ = id => document.getElementById(id);
let state = null;
let currentFrame = null;
const chatSignatures = new Set();
let catalog = [];
let protocolAdded = false;
let chatItems = [];
let historyCursor = 0;
let manualSlots = [], activeSlot = 0, manualFrameRef = null, submittingManual = false;
let manualTargets = [];

function sameFrame(a, b) {
  return a != null && b != null && a.life_id === b.life_id && a.env_step === b.env_step;
}

function canSelectTarget(frameRef) {
  return state && !state.busy && !state.read_only && !submittingManual
    && state.phase === 'observation_ready' && sameFrame(frameRef, state.observation?.frame_ref);
}

function refreshTargetPickers() {
  document.querySelectorAll('.object-picker').forEach(picker => {
    const enabled = canSelectTarget(picker.frameRef);
    const selected = sameFrame(manualFrameRef, picker.frameRef) ? manualTargets[activeSlot] : null;
    picker.querySelectorAll('.object-target').forEach(button => {
      button.disabled = !enabled;
      const active = enabled && button.dataset.objectId === String(selected);
      button.classList.toggle('selected', active);
      button.setAttribute('aria-pressed', String(active));
    });
    picker.querySelector('.object-picker-status').textContent = !picker.querySelectorAll('.object-target').length
      ? '本帧没有带帧内 ID 的可见对象。' : !enabled
      ? '仅当前可操作观测中的对象可选择；历史观测保留作参考。'
      : selected ? `已为动作槽 ${activeSlot + 1} 选择 ${selected}；选择对象动作后可执行。`
      : '点击对象填入当前动作槽的 obj_frame_id；也可以先选对象,再选动作。点击不会执行。';
  });
}

function openManual() {
  if (!canSelectTarget(state?.observation?.frame_ref)) return;
  manualSlots = Array.from({length: state.max_actions_per_decision}, () => null);
  manualTargets = Array(manualSlots.length).fill(null);
  activeSlot = 0; manualFrameRef = state.observation.frame_ref;
  for (const id of ['manualSlots', 'clearSlot', 'cancelManual', 'manualCatalog', 'manualArgs', 'manualExecute', 'captureFrame', 'selectOnImage']) $(id).hidden = false;
  for (const id of ['inferAction', 'manualMode', 'executeAction']) $(id).hidden = true;
  showManualSlot();
}

function selectObjectTarget(frameRef, objectId) {
  if (!canSelectTarget(frameRef)) return;
  if (!sameFrame(manualFrameRef, frameRef)) openManual();
  saveManualSlot();
  manualTargets[activeSlot] = objectId;
  const input = $('manualArgs').querySelector('[data-name="obj_frame_id"]');
  if (input) {
    input.value = objectId;
    saveManualSlot();
  }
  refreshTargetPickers();
  $('actionControls').scrollIntoView({behavior: 'smooth', block: 'start'});
}

function renderObjectPicker(perception, frameRef, highlight) {
  // Only public, visible objects from this observation are actionable. Never
  // source IDs from the global layout or the accumulated supervisor debug list.
  const objects = perception?.exteroception?.objects;
  if (!Array.isArray(objects)) return;
  const picker = document.createElement('div');
  picker.className = 'object-picker'; picker.frameRef = frameRef;
  const heading = document.createElement('b'); heading.textContent = 'Grounded action · 选择 frame id';
  picker.appendChild(heading);
  const buttons = document.createElement('div'); buttons.className = 'object-targets';
  objects.filter(object => Number.isInteger(object.obj_frame_id) && object.obj_frame_id > 0).forEach(object => {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'object-target';
    button.dataset.objectId = String(object.obj_frame_id);
    button.disabled = true;
    const label = document.createElement('strong'); label.textContent = object.semantic_class || 'object';
    const id = document.createElement('code'); id.textContent = object.obj_frame_id;
    button.appendChild(label); button.appendChild(id);
    const bbox = object.bbox_2d;
    if (Array.isArray(bbox) && bbox.length === 4) {
      const position = document.createElement('span');
      position.textContent = `画面中心 x ${Math.round((bbox[0] + bbox[2]) * 50)}% · y ${Math.round((bbox[1] + bbox[3]) * 50)}%`;
      button.appendChild(position);
      if (highlight) {
        const show = () => {
          highlight.hidden = false;
          Object.assign(highlight.style, {left: `${bbox[0] * 100}%`, top: `${bbox[1] * 100}%`,
            width: `${(bbox[2] - bbox[0]) * 100}%`, height: `${(bbox[3] - bbox[1]) * 100}%`});
        };
        const hide = () => { highlight.hidden = true; };
        button.onmouseenter = show; button.onfocus = show;
        button.onmouseleave = hide; button.onblur = hide;
      }
    }
    button.title = pretty({obj_frame_id: object.obj_frame_id, semantic_class: object.semantic_class,
      bbox_2d: object.bbox_2d, bbox_3d: object.bbox_3d});
    button.onclick = () => selectObjectTarget(frameRef, object.obj_frame_id);
    buttons.appendChild(button);
  });
  picker.appendChild(buttons);
  const status = document.createElement('p'); status.className = 'object-picker-status';
  status.textContent = buttons.children.length ? '正在同步观测状态…' : '本帧没有带帧内 ID 的可见对象。';
  picker.appendChild(status); $('objectTargets').replaceChildren(picker);
}

function selectManualAction(item) {
  saveManualSlot();
  if (manualSlots[activeSlot]?.name !== item.name) manualSlots[activeSlot] = {name: item.name, values: {}};
  showManualSlot();
}

function saveManualSlot() {
  const slot = manualSlots[activeSlot];
  if (!slot) return;
  $('manualArgs').querySelectorAll('[data-name]').forEach(input => {
    slot.values[input.dataset.name] = input.value;
  });
}

function renderManualSlots() {
  $('manualSlots').replaceChildren();
  manualSlots.forEach((slot, index) => {
    const button = document.createElement('button');
    button.className = 'manual-slot' + (index === activeSlot ? ' selected' : '');
    button.textContent = `${index + 1}. ${slot?.name || 'Empty'}`;
    button.setAttribute('aria-pressed', String(index === activeSlot));
    button.onclick = () => { saveManualSlot(); activeSlot = index; showManualSlot(); };
    $('manualSlots').appendChild(button);
  });
}

function showManualSlot() {
  const slot = manualSlots[activeSlot];
  document.querySelectorAll('.manual-choice').forEach(button => {
    button.classList.toggle('selected', button.dataset.name === slot?.name);
  });
  renderManualFields(catalog.find(item => item.name === slot?.name));
  $('manualArgs').querySelectorAll('[data-name]').forEach(input => {
    if (Object.hasOwn(slot?.values || {}, input.dataset.name)) input.value = slot.values[input.dataset.name];
  });
  renderManualSlots();
  refreshTargetPickers();
}

function closeManual() {
  for (const id of ['manualSlots', 'clearSlot', 'cancelManual', 'manualCatalog', 'manualArgs', 'manualExecute', 'captureFrame', 'selectOnImage']) $(id).hidden = true;
  for (const id of ['inferAction', 'manualMode', 'executeAction']) $(id).hidden = false;
  if (currentFrame) { currentFrame.onclick = null; currentFrame.style.cursor = ''; }
  manualSlots = []; manualFrameRef = null; manualTargets = [];
  refreshTargetPickers();
}

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: {'Content-Type': 'application/json'},
    cache: 'no-store',
    ...options,
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}

// Compact JSON: objects keep one key per line, short arrays (coordinates,
// vectors, small argument objects) stay inline instead of exploding vertically.
const INLINE_LIMIT = 90;
function stringifyCompact(value, depth) {
  const pad = '  '.repeat(depth), padIn = '  '.repeat(depth + 1);
  if (value === null || value === undefined || typeof value !== 'object') {
    return JSON.stringify(value ?? null);
  }
  if (Array.isArray(value)) {
    const parts = value.map(item => stringifyCompact(item, depth + 1));
    const flat = '[' + parts.join(', ') + ']';
    if (!flat.includes('\n') && flat.length <= INLINE_LIMIT) return flat;
    return '[\n' + parts.map(part => padIn + part).join(',\n') + '\n' + pad + ']';
  }
  const entries = Object.entries(value).map(([key, item]) =>
    padIn + JSON.stringify(key) + ': ' + stringifyCompact(item, depth + 1));
  return entries.length ? '{\n' + entries.join(',\n') + '\n' + pad + '}' : '{}';
}
function pretty(value, fallback = '--') {
  return value == null ? fallback : stringifyCompact(value, 0);
}

// bbox_3d_segments only feeds the semantic wireframe overlay; the model never
// receives it, so the input blocks shown here mirror the stripped payload.
function stripRenderGeometry(value) {
  if (Array.isArray(value)) return value.map(stripRenderGeometry);
  if (value && typeof value === 'object') {
    const copy = {};
    for (const [key, item] of Object.entries(value)) {
      if (key !== 'bbox_3d_segments') copy[key] = stripRenderGeometry(item);
    }
    return copy;
  }
  return value;
}

// The image manifest lists notebook (memory) frames first, then the current
// frame; each entry renders the archived observation so memory stays reviewable.
function renderImageStrip(block, manifest, memory, currentEnvStep) {
  const notes = new Map((memory?.images || [])
    .map(item => [`${item.life_id}:${item.env_step}`, item.note]));
  const frames = [];
  const byFrame = new Map();
  manifest.forEach(entry => {
    const key = `${entry.life_id}:${entry.env_step}`;
    let frame = byFrame.get(key);
    if (!frame) {
      frame = {life_id: entry.life_id, env_step: entry.env_step,
               game_time: entry.game_time_seconds, kinds: []};
      byFrame.set(key, frame);
      frames.push(frame);
    }
    // Protocol v43 manifests carry only rgb frames and omit kind entirely.
    const kind = entry.kind || 'rgb';
    if (!frame.kinds.includes(kind)) frame.kinds.push(kind);
  });
  const strip = document.createElement('div');
  strip.className = 'frame-strip';
  frames.forEach(frame => {
    const figure = document.createElement('figure');
    figure.className = 'frame-card' + (frame.env_step === currentEnvStep ? ' current' : '');
    frame.kinds.forEach(kind => {
      const link = document.createElement('a');
      link.target = '_blank'; link.rel = 'noopener';
      link.href = `/api/${kind === 'semantic' ? 'segmentation-image' : 'observation-image'}?v=${frame.env_step}`;
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.alt = `${kind} frame · life ${frame.life_id} · step ${frame.env_step}`;
      img.src = link.href;
      link.appendChild(img);
      figure.appendChild(link);
    });
    const caption = document.createElement('figcaption');
    const note = notes.get(`${frame.life_id}:${frame.env_step}`);
    caption.textContent = [
      `life ${frame.life_id} · step ${frame.env_step}`,
      frame.game_time != null ? `t ${(+frame.game_time).toFixed(1)}s` : null,
      note ? `note: ${note}` : null,
      frame.env_step === currentEnvStep ? 'current' : null,
    ].filter(Boolean).join(' · ');
    figure.appendChild(caption);
    strip.appendChild(figure);
  });
  block.appendChild(strip);
}

function addMetaLine(target, text) {
  const line = document.createElement('p');
  line.className = 'msg-meta';
  line.textContent = text;
  target.appendChild(line);
}

function addFold(target, summary, value) {
  const details = document.createElement('details');
  details.className = 'fold';
  details.innerHTML = `<summary>${summary}</summary><pre></pre>`;
  details.querySelector('pre').textContent =
    typeof value === 'string' ? value : pretty(value);
  target.appendChild(details);
}

// Fold text independently of images so visual review stays immediately available.
function foldMessageText(target) {
  target.querySelectorAll('pre').forEach(pre => {
    if (pre.closest('details')) return;
    const details = document.createElement('details');
    details.className = 'fold';
    const summary = document.createElement('summary');
    const label = pre.closest('.input-block')?.querySelector('b')?.textContent;
    summary.textContent = label ? `${label} · 查看文字详情` : '查看文字详情';
    pre.replaceWith(details);
    details.append(summary, pre);
  });
}

function actionText(item) {
  return `${item.name} ${JSON.stringify(item.arguments || {})}`;
}

function renderModelRequest(target, body) {
  const request = body.request || {};
  const messages = request.messages || [];
  let images = 0;
  messages.forEach(message => Array.isArray(message.content) &&
    message.content.forEach(part => part.type === 'image_file' && images++));
  addFold(target,
    `request · ${request.model || '--'} · ${messages.length} messages · ${images} images`,
    request);
}

function renderModelResponse(target, body) {
  let parsed = null;
  try { parsed = JSON.parse(body.raw_text); } catch (_) {}
  const usage = body.usage || {};
  addMetaLine(target, [
    body.model,
    body.api_seconds != null ? `api ${(+body.api_seconds).toFixed(2)}s` : null,
    usage.total_tokens != null
      ? `${usage.total_tokens} tokens (${usage.prompt_tokens}+${usage.completion_tokens})`
      : null,
    body.finish_reason,
  ].filter(Boolean).join(' · '));
  const lines = [];
  if (parsed && typeof parsed === 'object') {
    for (const key of ['observation', 'reasoning']) {
      if (parsed[key] != null) lines.push(`${key}: ${parsed[key]}`);
    }
    const acts = parsed.actions || (parsed.action ? [parsed.action] : []);
    for (const item of acts) lines.push(`action: ${actionText(item)}`);
    const known = new Set(['observation', 'reasoning', 'actions', 'action']);
    for (const key of Object.keys(parsed)) {
      if (!known.has(key)) lines.push(`${key}: ${JSON.stringify(parsed[key])}`);
    }
  } else {
    lines.push(body.raw_text || '');
  }
  const pre = document.createElement('pre');
  pre.textContent = lines.join('\n');
  target.appendChild(pre);
  if (body.usage) addFold(target, 'usage & latency', body.usage);
}

function renderDecision(target, body, manual) {
  const meta = [];
  if (body.agent_inference_seconds != null) {
    meta.push(`inference ${(+body.agent_inference_seconds).toFixed(1)}s`);
  }
  meta.push(`source: ${body.action_source || (manual ? 'manual' : 'model')}`);
  addMetaLine(target, meta.join(' · '));
  const lines = (body.action?.actions || []).map(actionText);
  if (lines.length) {
    const pre = document.createElement('pre');
    pre.textContent = lines.join('\n');
    target.appendChild(pre);
  }
  if (body.parse_error) {
    const line = document.createElement('p');
    line.className = 'parse-error';
    line.textContent = `parse error: ${body.parse_error}`;
    target.appendChild(line);
  }
}

function renderActionResult(target, body) {
  const actions = body.action?.actions || [];
  const results = body.result || [];
  const actionFeedback = body.action_feedback;
  const feedbacks = actionFeedback?.last_actions?.map(entry => entry.execution || {}) || [];
  actions.forEach((item, index) => {
    const feedback = feedbacks[index] || {};
    const result = results[index] || {};
    const status = feedback.status;
    const ok = status === 'completed';
    const line = document.createElement('div');
    line.className = `result-line ${ok ? 'ok' : 'fail'}`;
    line.textContent = `${ok ? '✓' : '✗'} ${actionText(item)}`;
    target.appendChild(line);
    const notes = [];
    if (status) notes.push(`execution: ${status}`);
    if (feedback.detail) notes.push(feedback.detail);
    if (feedback.timing) {
      const {start_game_time_seconds: start, end_game_time_seconds: end} = feedback.timing;
      notes.push(`game time: ${start ?? '?'} → ${end ?? '?'} s`);
    }
    for (const [key, value] of Object.entries(result)) {
      if (key === 'ok' || key === 'reason' || (key === 'rejected' && !value)) continue;
      notes.push(`${key}: ${typeof value === 'number'
        ? +value.toFixed(3) : JSON.stringify(value)}`);
    }
    if (notes.length) {
      const pre = document.createElement('pre');
      pre.textContent = notes.join('\n');
      target.appendChild(pre);
    }
  });
  if (actionFeedback) addFold(target, 'Action feedback', actionFeedback);
  const meta = [];
  if (body.action_source) meta.push(`source: ${body.action_source}`);
  if (body.human_confirmed) meta.push('human confirmed');
  if (meta.length) addMetaLine(target, meta.join(' · '));
}

function renderAgentError(target, body) {
  const pre = document.createElement('pre');
  pre.textContent = body.error || '';
  target.appendChild(pre);
  if (body.agent_debug) addFold(target, 'agent debug', body.agent_debug);
}

function addChat(role, title, body, kind = '', record = null) {
  const signature = record ? `record:${record.record_id}` : `${role}|${title}|${JSON.stringify(body)}`;
  if (chatSignatures.has(signature)) return;
  chatSignatures.add(signature);
  chatItems.push({role, title, body, kind});
  const log = $('chatLog');
  const item = document.createElement('article');
  item.className = `chat-item ${role} ${kind}`;
  const timestamp = record?.recorded_at ? new Date(record.recorded_at).toLocaleTimeString() : '';
  item.innerHTML = `<div class="chat-meta"><strong>${title}</strong><span>${timestamp}</span></div><div class="chat-body"></div>`;
  const target = item.querySelector('.chat-body');
  if (role === 'environment' && kind === 'input' && body && typeof body === 'object') {
    if (currentFrame) { currentFrame.onclick = null; currentFrame.style.cursor = ''; }
    currentFrame = null;
    $('objectTargets').replaceChildren();
    body = stripRenderGeometry(body);
    const {image, image_key, images, schema_version, obs_id, frame_ref, agent_step, elapsed_seconds, perception, memory, action_feedback, last_actions, event_feedback, solution_plan, layout_3d, trajectory, ...details} = body;
    const groups = [['Frame', image, 'frame'], ['State', details, 'state'], ['Images', images, 'images'], ['Solution plan', solution_plan, 'plan'], ['Agent memory', memory, 'agent-memory'], ['Event feedback', event_feedback, 'events'], ['Semantic info', perception, 'vision'], ['3D layout', layout_3d, 'layout'], ['Trajectory', trajectory, 'action']];
    groups.forEach(([label, value, cls]) => {
      if (value == null || (Array.isArray(value) && !value.length)) return;
      const block = document.createElement('section');
      block.className = `input-block ${cls}`;
      block.innerHTML = `<b>${label}</b><pre></pre>`;
      const pre = block.querySelector('pre');
      pre.textContent = typeof value === 'string' ? value : pretty(value);
      if (cls === 'images' && Array.isArray(value) && value.length
          && value.every(item => item && typeof item.env_step === 'number')) {
        renderImageStrip(block, value, memory, body.env_step);
        pre.remove();
        addFold(block, 'image manifest', value);
        target.appendChild(block);
        return;
      }
      let highlight = null;
      if (body.image && (cls === 'frame' || cls === 'vision')) {
        const img = document.createElement('img');
        img.className = 'history-frame';
        const endpoint = cls === 'vision' ? 'segmentation-image' : 'observation-image';
        img.src = `/api/${endpoint}?v=${encodeURIComponent(body.image_key)}`;
        img.alt = cls === 'vision' ? 'Object box overlay for review' : 'Agent input RGB frame';
        if (cls === 'frame') currentFrame = img;
        if (cls === 'vision') {
          const preview = document.createElement('div'); preview.className = 'target-preview';
          highlight = document.createElement('div'); highlight.className = 'target-highlight'; highlight.hidden = true;
          preview.appendChild(img); preview.appendChild(highlight); block.insertBefore(preview, pre);
        } else block.insertBefore(img, pre);
      }
      if (cls === 'vision') renderObjectPicker(perception, frame_ref, highlight);
      target.appendChild(block);
    });
    const diagnostics = document.createElement('details');
    diagnostics.innerHTML = '<summary>Diagnostics</summary><pre></pre>';
    diagnostics.querySelector('pre').textContent = pretty({schema_version, agent_step, elapsed_seconds});
    target.appendChild(diagnostics);
  } else if (kind === 'model_request') renderModelRequest(target, body);
  else if (kind === 'model_response') renderModelResponse(target, body);
  else if (kind === 'agent_action') renderDecision(target, body, false);
  else if (kind === 'manual_action') renderDecision(target, body, true);
  else if (kind === 'action_result') renderActionResult(target, body);
  else if (kind === 'agent_error') renderAgentError(target, body);
  else { const pre=document.createElement('pre'); pre.textContent=typeof body==='string'?body:pretty(body); target.appendChild(pre); }
  foldMessageText(target);
  if (kind === 'protocol') log.prepend(item);
  else log.appendChild(item);
  $('chatCount').textContent = `${chatItems.length} 条消息`;
}

function renderManualFields(item) {
  const box = $('manualArgs'); box.innerHTML = '';
  Object.entries(item?.parameters?.properties || {}).forEach(([name, schema]) => {
    const label = document.createElement('label'); label.textContent = `${name} · ${schema.description || schema.type}`;
    const input = document.createElement(schema.enum ? 'select' : schema.type === 'array' && name === 'segments' ? 'textarea' : 'input');
    input.dataset.name = name; input.dataset.valueType = schema.type;
    input.required = item.parameters.required.includes(name);
    if (schema.enum) schema.enum.forEach(value => { const option = document.createElement('option'); option.value = value; option.textContent = value; input.appendChild(option); });
    else if (schema.type === 'number' || schema.type === 'integer') {
      input.type = 'number'; input.step = schema.type === 'integer' ? '1' : 'any';
      if (schema.minimum != null) input.min = schema.minimum;
      if (schema.maximum != null) input.max = schema.maximum;
    }
    if (schema.default != null) input.value = schema.default;
    if (name === 'obj_frame_id') {
      if (manualTargets[activeSlot]) input.value = manualTargets[activeSlot];
      input.oninput = () => {
        manualTargets[activeSlot] = input.value.trim() || null;
        saveManualSlot(); refreshTargetPickers();
      };
    }
    input.placeholder = name === 'image_xy' ? '0.50,0.45' : schema.type === 'array' ? 'JSON array' : '';
    label.appendChild(input); box.appendChild(label);
  });
}

function renderHistory(records) {
  for (const record of records) {
    historyCursor = Math.max(historyCursor, record.record_id);
    const {type, record_id, recorded_at, ...body} = record;
    if (type === 'observation') {
      const {obs_path, ...observation} = body;
      addChat('environment', 'Environment · observation', {...observation,
        image: obs_path ? 'RGB frame' : null, image_key: `${body.env_step}:${body.agent_step}`}, 'input', record);
    } else {
      const names = {
        model_request: ['agent', 'Model · actual request'],
        model_response: ['agent', 'Model · response'],
        model_error: ['agent', 'Model · request error'],
        agent_action: ['agent', 'Agent · decision'],
        manual_action: ['agent', 'Human · selected action'],
        memory_update: ['agent', 'Agent · memory update'],
        action_result: ['environment', 'Environment · action result'],
        agent_error: ['agent', 'Agent · error'],
        run_end: ['environment', 'Environment · Final result'],
      };
      const entry = names[type];
      if (entry) addChat(entry[0], entry[1], body, type, record);
    }
  }
}
function groupFor(item) {
  return item.category === 'grounded' ? 'Grounded' : '非 Grounded(Egocentric)';
}
function renderSeen(seenDebug) {
  const panel = $('seenPanel');
  if (!seenDebug || !Array.isArray(seenDebug.seen) || !seenDebug.seen.length) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  $('seenCount').textContent = `${seenDebug.seen.length} 个 · 当前 step ${seenDebug.env_step}`;
  const chips = $('seenChips');
  chips.innerHTML = '';
  seenDebug.seen.forEach(entry => {
    const chip = document.createElement('span');
    chip.className = 'seen-chip' + (entry.new ? ' new' : '');
    chip.title = `${entry.targetname} · 首见 life ${entry.life_id} · step ${entry.first_env_step}`;
    chip.textContent = entry.new ? `● ${entry.name}` : entry.name;
    chips.appendChild(chip);
  });
}
function render(next) {
  state = next;
  if (manualFrameRef && (!sameFrame(manualFrameRef, next.observation?.frame_ref)
      || next.read_only || next.phase !== 'observation_ready')) closeManual();
  if (!protocolAdded && next.observation) {
    protocolAdded = true;
    request('/api/agent-protocol').then(protocol => {
      const prompt = protocol.shared_protocol_prompt || protocol.method_system_prompt;
      if (!prompt) { protocolAdded = false; return; }
      addChat('environment', protocol.shared_protocol_prompt ? 'General prompt' : 'System prompt', prompt, 'protocol');
    }).catch(() => { protocolAdded = false; });
  }
  $('methodBadge').textContent = next.method || '--';
  $('phaseBadge').textContent = next.busy || next.phase;
  $('phaseBadge').className = `badge ${next.completed ? 'ok' : next.timed_out || next.stopped ? 'bad' : ''}`;
  $('time').textContent = `游戏 ${next.game_time_seconds.toFixed(2)}s · Agent ${next.agent_time_seconds.toFixed(2)}s · 预算 ${next.elapsed_seconds.toFixed(2)}s / ${(next.elapsed_seconds + next.remaining_seconds).toFixed(2)}s`;
  $('busyText').textContent = next.busy ? `正在执行:${next.busy}` : '';
  renderSeen(next.seen_debug);
  $('error').hidden = !next.last_error;
  $('error').textContent = next.last_error || '';


  const idle = !next.busy && !next.read_only;
  $('inferAction').disabled = !idle || next.phase !== 'observation_ready';
  $('manualMode').disabled = !idle || next.phase !== 'observation_ready';
  $('executeAction').disabled = !idle || next.phase !== 'action_ready';
  $('manualExecute').disabled = submittingManual || !idle || next.phase !== 'observation_ready';
  $('executeAction').textContent = 'Execute action';
  $('stopRun').disabled = !idle || next.phase === 'finished';
  $('actionControls').hidden = !!next.read_only;
  $('captureFrame').disabled = !currentFrame;
  $('selectOnImage').disabled = !idle || next.phase !== 'observation_ready' || !currentFrame;
  refreshTargetPickers();
}

async function operate(url) {
  try {
    const next = await request(url, {method: 'POST', body: '{}'});
    renderHistory(await request(`/api/history?after=${historyCursor}`));
    render(next);
  } catch (error) {
    $('error').hidden = false;
    $('error').textContent = error.message;
    try { render(await request('/api/state')); } catch (_) {}
  }
}

$('inferAction').onclick = () => operate('/api/infer-action');
$('executeAction').onclick = () => operate('/api/execute-action');
$('manualMode').onclick = openManual;
$('clearSlot').onclick = () => { manualSlots[activeSlot] = null; manualTargets[activeSlot] = null; showManualSlot(); };
$('cancelManual').onclick = closeManual;
$('captureFrame').onclick = () => { currentFrame?.scrollIntoView({behavior:'smooth', block:'center'}); };
$('selectOnImage').onclick = () => {
  if (!currentFrame) return;
  currentFrame.style.cursor = 'crosshair';
  currentFrame.onclick = e => {
    const r = e.target.getBoundingClientRect();
    const xy = [+((e.clientX-r.left)/r.width).toFixed(4), +((e.clientY-r.top)/r.height).toFixed(4)];
    const input = $('manualArgs').querySelector('input[data-name="image_xy"]');
    if (input) input.value = xy.join(',');
    e.target.style.cursor = 'default'; e.target.onclick = null;
    $('actionControls').scrollIntoView({behavior:'smooth', block:'start'});
  };
  currentFrame.scrollIntoView({behavior:'smooth', block:'center'});
};
$('manualExecute').onclick = async () => {
  if (submittingManual) return;
  try {
    saveManualSlot();
    const actions = [];
    manualSlots.forEach((slot, index) => {
      if (!slot) return;
      activeSlot = index; showManualSlot();
      const args = {};
      $('manualArgs').querySelectorAll('[data-name]').forEach(input => {
        if (!input.reportValidity()) throw new Error(`Action ${index + 1}: invalid ${input.dataset.name}`);
        if (!input.value.trim()) return;
        let value = input.value;
        try {
          if (input.dataset.valueType === 'array') value = JSON.parse(value.trim().startsWith('[') ? value : `[${value}]`);
          else if (input.dataset.valueType === 'number' || input.dataset.valueType === 'integer') value = Number(input.value);
        } catch (_) { throw new Error(`Action ${index + 1}: invalid ${input.dataset.name}`); }
        args[input.dataset.name] = value;
      });
      actions.push({name: slot.name, arguments: args});
    });
    if (!actions.length) throw new Error('Select at least one action.');
    const payload = {frame_ref: manualFrameRef, actions};
    submittingManual = true; $('manualExecute').disabled = true;
    const next = await request('/api/execute-selected', {method: 'POST', body: JSON.stringify(payload)});
    renderHistory(await request(`/api/history?after=${historyCursor}`));
    render(next);
    closeManual();
  } catch (error) { $('error').hidden = false; $('error').textContent = error.message; }
  finally {
    submittingManual = false;
    $('manualExecute').disabled = !state || !!state.busy || !!state.read_only || state.phase !== 'observation_ready';
  }
};
$('stopRun').onclick = () => {
  if (confirm('确定终止本次 supervised experiment？')) operate('/api/stop');
};

async function poll() {
  try {
    renderHistory(await request(`/api/history?after=${historyCursor}`));
    render(await request('/api/state'));
  }
  catch (error) {
    $('phaseBadge').textContent = '连接失败';
    $('error').hidden = false;
    $('error').textContent = error.message;
  } finally {
    setTimeout(poll, 600);
  }
}

request('/api/action-catalog').then(items => { catalog = items; const box = $('manualCatalog'); const groups = {}; items.forEach(item => (groups[groupFor(item)] ||= []).push(item)); Object.entries(groups).forEach(([group, values]) => { const section=document.createElement('section'); section.className='action-group'; section.innerHTML=`<h3>${group}</h3>`; values.forEach(item => { const b=document.createElement('button'); b.className='manual-choice'; b.dataset.name=item.name; b.textContent=item.name; b.onclick=()=>selectManualAction(item); section.appendChild(b); }); box.appendChild(section); }); }).catch(() => {});
poll();
