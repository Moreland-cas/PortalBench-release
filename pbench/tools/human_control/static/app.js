const $ = id => document.getElementById(id);
let state = null;
let actions = [];
let selectedImageField = null;
const segmentationApi = {
  name: 'get_perception',
  description: '获取当前画面的实例信息和 3D bbox segments,并显示标注画面。',
  query: true,
  arguments: [
    {name: 'draw_bbox_type', description: '3d|2d', required: false, default: '3d'},
    {name: 'visibility_mode', description: 'all_corners|nearest_corner', required: false, default: 'all_corners'},
    {name: 'max_distance', description: 'optional number', required: false, default: '4096'},
    {name: 'classnames', description: 'optional JSON array of Source classnames', required: false},
  ],
};
const sceneSegmentationApi = {
  ...segmentationApi,
  name: 'get_scene_perception',
  description: 'YAML 场景实体',
};

async function request(url, options = {}) {
  const response = await fetch(url, {
    headers: {'Content-Type': 'application/json'},
    cache: 'no-store',
    ...options,
  });
  const type = response.headers.get('content-type') || '';
  const body = type.includes('json') ? await response.json() : null;
  if (!response.ok) throw new Error(body?.error || `HTTP ${response.status}`);
  return body;
}

function fieldKind(argument) {
  const text = `${argument.name} ${argument.description}`.toLowerCase();
  if (argument.name === 'visibility_mode') return ['choice', ['all_corners', 'nearest_corner']];
  if (argument.name === 'draw_bbox_type') return ['choice', ['3d', '2d']];
  if (argument.name === 'direction') return ['choice', ['left', 'right', 'up', 'down']];
  if (argument.name === 'portal_color') return ['choice', ['blue', 'orange']];
  if (/number|integer|seconds|degrees|radius|timeout|tolerance/.test(text)) return ['number'];
  if (/json array|\[.*\]/.test(text)) return ['json'];
  return ['text'];
}

function renderActionForm() {
  const action = actions.find(item => item.name === $('actionSelect').value);
  $('argumentFields').innerHTML = '';
  selectedImageField = null;
  if (!action) return;
  $('actionDescription').textContent = action.description;
  for (const argument of action.arguments) {
    if (argument.name === 'entity_info') {
      const group = document.createElement('div');
      group.className = 'entity-info-fields';
      group.title = argument.description;

      const heading = document.createElement('small');
      heading.className = 'field-group-title';
      heading.textContent = 'entity_info(targetname 和 entity_index 至少填写一个)';
      group.append(heading);

      for (const field of [
        {name: 'targetname', type: 'text', placeholder: '例如 cube-1'},
        {name: 'entity_index', type: 'number', placeholder: '例如 38'},
      ]) {
        const fieldLabel = document.createElement('label');
        fieldLabel.textContent = `${field.name}(可选)`;
        const fieldInput = document.createElement('input');
        fieldInput.type = field.type;
        fieldInput.placeholder = field.placeholder;
        fieldInput.dataset.entityInfoField = field.name;
        if (field.type === 'number') {
          fieldInput.min = '0';
          fieldInput.step = '1';
        }
        fieldLabel.append(fieldInput);
        group.append(fieldLabel);
      }
      $('argumentFields').append(group);
      continue;
    }

    const label = document.createElement('label');
    label.textContent = `${argument.name}${argument.required ? ' *' : '(可选)'}`;
    const [kind, choices] = fieldKind(argument);
    let input;
    if (kind === 'choice') {
      input = document.createElement('select');
      for (const choice of choices) input.add(new Option(choice, choice));
    } else {
      input = document.createElement('input');
      input.type = kind === 'number' ? 'number' : 'text';
      if (kind === 'number') input.step = 'any';
      if (argument.name === 'obj_frame_id') {
        input.min = '1';
        input.step = '1';
      }
      if (kind === 'json') {
        input.placeholder = argument.name === 'point' ? '[0, 0, 0]' : '[0.5, 0.5]';
      }
    }
    input.dataset.argument = argument.name;
    input.dataset.kind = kind;
    input.dataset.required = String(argument.required);
    if (argument.default !== undefined) input.value = argument.default;
    input.title = argument.description;
    label.append(input);
    if (argument.name === 'image_xy') {
      selectedImageField = input;
      const help = document.createElement('small');
      help.textContent = '也可以点击左侧截图选择归一化坐标';
      label.append(help);
    }
    $('argumentFields').append(label);
  }
}

function actionPayload() {
  const args = {};
  for (const input of $('argumentFields').querySelectorAll('[data-argument]')) {
    const raw = input.value.trim();
    if (!raw) {
      if (input.dataset.required === 'true') throw new Error(`${input.dataset.argument} 是必填参数`);
      continue;
    }
    if (input.dataset.kind === 'number') args[input.dataset.argument] = Number(raw);
    else if (input.dataset.kind === 'json') {
      try { args[input.dataset.argument] = JSON.parse(raw); }
      catch (_) { throw new Error(`${input.dataset.argument} 必须是合法 JSON`); }
    } else args[input.dataset.argument] = raw;
  }

  const action = actions.find(item => item.name === $('actionSelect').value);
  const acceptsEntityInfo = action?.arguments.some(item => item.name === 'entity_info');
  if (acceptsEntityInfo) {
    const targetName = $('argumentFields')
      .querySelector('[data-entity-info-field="targetname"]')?.value.trim() || '';
    const entityIndexRaw = $('argumentFields')
      .querySelector('[data-entity-info-field="entity_index"]')?.value.trim() || '';

    if (targetName || entityIndexRaw) {
      const entityInfo = {};
      if (targetName) entityInfo.targetname = targetName;
      if (entityIndexRaw) {
        const entityIndex = Number(entityIndexRaw);
        if (!Number.isInteger(entityIndex) || entityIndex < 0) {
          throw new Error('entity_index 必须是非负整数');
        }
        entityInfo.entity_index = entityIndex;
      }
      args.entity_info = entityInfo;
    }

    const selections = Number(Object.hasOwn(args, 'entity_info')) +
      Number(Object.hasOwn(args, 'obj_frame_id'));
    if (selections !== 1) {
      throw new Error('entity_info 和 obj_frame_id 必须且只能填写一个');
    }
  }
  return {name: $('actionSelect').value, arguments: args};
}

async function refreshFrame() {
  const response = await fetch(`/api/frame?t=${Date.now()}`, {cache: 'no-store'});
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try { message = (await response.json()).error || message; } catch (_) {}
    throw new Error(message);
  }
  const old = $('frame').dataset.url;
  if (old) URL.revokeObjectURL(old);
  const url = URL.createObjectURL(await response.blob());
  $('frame').dataset.url = url;
  $('frame').src = url;
  await $('frame').decode();
  $('frame').hidden = false;
  $('framePlaceholder').hidden = true;
  $('marker').hidden = true;
  $('viewportHelp').textContent = '点击刷新获取游戏截图。';
}

function renderState(next) {
  state = next;
  $('controlBadge').textContent = next.control === 'api' ? 'HUMAN API' : 'HUMAN NATIVE';
  $('modeBadge').textContent = next.mode.toUpperCase();
  $('statusBadge').textContent = next.stopped ? (next.completed ? '已完成' : '已停止') : '运行中';
  $('statusBadge').className = `badge ${next.completed ? 'ok' : next.stopped ? 'bad' : ''}`;
  $('apiPanel').hidden = next.control !== 'api';
  $('nativePanel').hidden = next.control !== 'native';
  $('freeFinish').hidden = next.benchmark;
  $('benchmarkFinish').hidden = !next.benchmark;
  $('mapYaml').textContent = next.map_yaml || '未提供(free 模式)';
  $('runDir').textContent = next.run_dir || '--';
  $('envStep').textContent = next.env_step;
  $('completionSource').textContent = next.completion_source || '--';
  $('error').hidden = !next.last_error;
  $('error').textContent = next.last_error || '';
  $('history').textContent = next.history.length
    ? next.history.map(item => JSON.stringify(item, null, 2)).join('\n')
    : '暂无记录';
  $('vscriptOutput').textContent = next.vscript_output || '暂无输出';
  $('pythonOutput').textContent = next.python_output || '暂无输出';
  document.querySelectorAll('button, select, input').forEach(el => {
    if (!['refreshFrame'].includes(el.id)) el.disabled = Boolean(next.stopped);
  });

  if (!actions.length && next.actions.length) {
    actions = [...next.actions, segmentationApi, sceneSegmentationApi];
    for (const action of actions) $('actionSelect').add(new Option(action.name, action.name));
    renderActionForm();
  }
}

async function poll() {
  try { renderState(await request('/api/state')); }
  catch (error) {
    $('statusBadge').textContent = '连接失败';
    $('error').hidden = false;
    $('error').textContent = error.message;
  } finally { setTimeout(poll, 600); }
}

$('actionSelect').addEventListener('change', renderActionForm);
$('refreshFrame').onclick = () => refreshFrame().catch(error => alert(error.message));
$('executeAction').onclick = async () => {
  try {
    $('executeAction').disabled = true;
    const payload = actionPayload();
    if (payload.name === 'get_perception' || payload.name === 'get_scene_perception') {
      const result = await request('/api/segmentation', {
        method: 'POST',
        body: JSON.stringify({
          ...payload.arguments,
          source: payload.name === 'get_scene_perception' ? 'scene' : 'generic',
        }),
      });
      const old = $('frame').dataset.url;
      if (old) URL.revokeObjectURL(old);
      const response = await fetch(
        `/api/instance-overlay?v=${result.overlay_version}`,
        {cache: 'no-store'},
      );
      if (!response.ok) throw new Error(`Overlay HTTP ${response.status}`);
      const url = URL.createObjectURL(await response.blob());
      $('frame').dataset.url = url;
      $('frame').src = url;
      await $('frame').decode();
      $('frame').hidden = false;
      $('framePlaceholder').hidden = true;
      $('marker').hidden = true;
      $('viewportHelp').textContent = `${payload.name}:检测到 ${result.instance_count} 个可见实例。`;
      renderState(await request('/api/state'));
    } else {
      await request('/api/action', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      await Promise.all([request('/api/state').then(renderState), refreshFrame()]);
    }
  } catch (error) { alert(error.message); }
  finally { if (!state?.stopped) $('executeAction').disabled = false; }
};

$('viewport').addEventListener('click', event => {
  if (!selectedImageField || $('frame').hidden) return;
  const rect = $('frame').getBoundingClientRect();
  if (!rect.width || event.clientX < rect.left || event.clientX > rect.right ||
      event.clientY < rect.top || event.clientY > rect.bottom) return;
  const x = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
  const y = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
  selectedImageField.value = JSON.stringify([Number(x.toFixed(6)), Number(y.toFixed(6))]);
  const viewportRect = $('viewport').getBoundingClientRect();
  $('marker').style.left = `${event.clientX - viewportRect.left}px`;
  $('marker').style.top = `${event.clientY - viewportRect.top}px`;
  $('marker').hidden = false;
});

document.querySelectorAll('[data-outcome]').forEach(button => {
  button.onclick = async () => {
    const outcome = button.dataset.outcome;
    if (!confirm(`确定以 ${outcome} 结束本次 free-play 会话？`)) return;
    try {
      await request('/api/manual-finish', {
        method: 'POST', body: JSON.stringify({outcome}),
      });
      renderState(await request('/api/state'));
    } catch (error) { alert(error.message); }
  };
});

poll();
refreshFrame().catch(error => {
  $('framePlaceholder').textContent = `截图失败:${error.message}`;
});
