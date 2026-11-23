const groupsEl = document.getElementById('testGroups');
const pythonTerminal = document.getElementById('pythonTerminal');
const consoleTerminal = document.getElementById('consoleTerminal');
const runStatus = document.getElementById('runStatus');
const stopButton = document.getElementById('stopButton');
const visualResult = document.getElementById('visualResult');
const currentCommand = document.getElementById('currentCommand');
let tests = {};
let lastLogId = 0;

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: {'Content-Type': 'application/json'},
    ...options,
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function inputFor(testId, spec) {
  const id = `${testId}-${spec.name}`;
  const label = document.createElement('label');
  label.textContent = spec.label;
  let input;
  if (spec.type === 'choice') {
    input = document.createElement('select');
    for (const choice of spec.choices) {
      const option = document.createElement('option');
      option.value = choice;
      option.textContent = choice;
      option.selected = choice === spec.default;
      input.appendChild(option);
    }
  } else {
    input = document.createElement('input');
    input.type = spec.type === 'str' ? 'text' : 'number';
    if (spec.type === 'float') input.step = 'any';
    input.value = spec.default ?? '';
  }
  input.id = id;
  input.dataset.param = spec.name;
  label.appendChild(input);
  return label;
}

function renderTests() {
  const byGroup = {};
  for (const [id, spec] of Object.entries(tests)) {
    (byGroup[spec.group] ||= []).push([id, spec]);
  }
  groupsEl.innerHTML = '';
  for (const [groupName, entries] of Object.entries(byGroup)) {
    const group = document.createElement('section');
    group.className = 'group';
    group.innerHTML = `<h2>${groupName}</h2>`;
    for (const [id, spec] of entries) {
      const card = document.createElement('div');
      card.className = 'test-card';
      card.dataset.risk = spec.risk;
      const title = document.createElement('div');
      title.className = 'test-title';
      title.innerHTML = `<h3>${spec.label}</h3>`;
      const params = document.createElement('div');
      params.className = 'params';
      for (const param of spec.params) params.appendChild(inputFor(id, param));
      if (spec.image_point_selector) {
        const picker = document.createElement('div');
        picker.className = 'image-point-picker';
        picker.innerHTML = `
          <div class="image-point-actions">
            <button type="button" class="secondary capture-game-image" data-picker-test-id="${id}">获取当前游戏截图</button>
            <button type="button" class="secondary select-image-point" data-picker-test-id="${id}" disabled>Select on image</button>
            <span class="image-point-value">尚未选择图片点</span>
          </div>
          <div class="image-point-canvas" hidden>
            <img alt="Current Portal 2 game image">
            <span class="image-point-marker" hidden></span>
          </div>`;
        card.appendChild(picker);
      }
      const run = document.createElement('button');
      run.className = 'run-test';
      run.textContent = spec.risk === 'safe' ? '执行' : '执行测试';
      run.dataset.testId = id;
      params.appendChild(run);
      card.prepend(title, Object.assign(document.createElement('p'), {textContent: spec.description}));
      card.appendChild(params);
      group.appendChild(card);
    }
    groupsEl.appendChild(group);
  }
}

async function runTest(testId) {
  const spec = tests[testId];
  if (spec.risk === 'world' && !confirm(`“${spec.label}”会改变当前游戏状态,确定执行？`)) return;
  const card = document.querySelector(`[data-test-id="${testId}"]`).closest('.test-card');
  const params = {};
  card.querySelectorAll('[data-param]').forEach(input => { params[input.dataset.param] = input.value; });
  try {
    await api('/api/run', {
      method: 'POST',
      body: JSON.stringify({
        test_id: testId,
        params,
        host: '127.0.0.1',
        netconport: Number(document.getElementById('netconport').value),
        window_title: document.getElementById('windowTitle').value,
      }),
    });
  } catch (error) {
    alert(error.message);
  }
}

groupsEl.addEventListener('click', event => {
  const button = event.target.closest('[data-test-id]');
  if (button) runTest(button.dataset.testId);
  const captureButton = event.target.closest('.capture-game-image');
  if (captureButton) captureGameImage(captureButton.dataset.pickerTestId);
  const selectButton = event.target.closest('.select-image-point');
  if (selectButton) toggleImageSelection(selectButton.dataset.pickerTestId);
  const canvas = event.target.closest('.image-point-canvas');
  if (canvas && canvas.classList.contains('selecting')) selectImagePoint(canvas, event);
});

async function captureGameImage(testId) {
  const card = document.querySelector(`[data-test-id="${testId}"]`).closest('.test-card');
  const captureButton = card.querySelector('.capture-game-image');
  const selectButton = card.querySelector('.select-image-point');
  const canvas = card.querySelector('.image-point-canvas');
  const image = canvas.querySelector('img');
  captureButton.disabled = true;
  captureButton.textContent = '截图中…';
  try {
    const title = encodeURIComponent(document.getElementById('windowTitle').value);
    const port = Number(document.getElementById('netconport').value);
    const response = await fetch(`/api/current-game-image?host=127.0.0.1&port=${port}&title=${title}&t=${Date.now()}`, {cache: 'no-store'});
    if (!response.ok) {
      let message = `HTTP ${response.status}`;
      try { message = (await response.json()).error || message; } catch (_) {}
      throw new Error(message);
    }
    if (image.dataset.objectUrl) URL.revokeObjectURL(image.dataset.objectUrl);
    const objectUrl = URL.createObjectURL(await response.blob());
    image.dataset.objectUrl = objectUrl;
    image.src = objectUrl;
    await image.decode();
    const marker = canvas.querySelector('.image-point-marker');
    marker.hidden = true;
    card.querySelector('.image-point-value').textContent = '截图已更新;可手输坐标或点选';
    canvas.hidden = false;
    canvas.classList.remove('selecting');
    selectButton.disabled = false;
    selectButton.textContent = 'Select on image';
  } catch (error) {
    alert(`获取游戏截图失败:${error.message}`);
  } finally {
    captureButton.disabled = false;
    captureButton.textContent = '刷新当前游戏截图';
  }
}

function toggleImageSelection(testId) {
  const card = document.querySelector(`[data-test-id="${testId}"]`).closest('.test-card');
  const canvas = card.querySelector('.image-point-canvas');
  const button = card.querySelector('.select-image-point');
  const selecting = canvas.classList.toggle('selecting');
  button.textContent = selecting ? '请点击图片上的目标点' : 'Select on image';
}

function selectImagePoint(canvas, event) {
  const card = canvas.closest('.test-card');
  const image = canvas.querySelector('img');
  const rect = image.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const u = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  const v = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height));
  card.querySelector('[data-param="u"]').value = u.toFixed(6);
  card.querySelector('[data-param="v"]').value = v.toFixed(6);
  const marker = canvas.querySelector('.image-point-marker');
  marker.style.left = `${u * 100}%`;
  marker.style.top = `${v * 100}%`;
  marker.hidden = false;
  card.querySelector('.image-point-value').textContent = `已选择 U=${u.toFixed(4)}, V=${v.toFixed(4)}`;
  canvas.classList.remove('selecting');
  card.querySelector('.select-image-point').textContent = '重新选择图片点';
}

function appendLogs(logs) {
  for (const log of logs) {
    lastLogId = Math.max(lastLogId, log.id);
    const line = document.createElement('span');
    line.className = `log-${log.source}`;
    line.textContent = `[${log.time}] [${log.source}] ${log.message}\n`;
    const target = log.source === 'CONSOLE' ? consoleTerminal : pythonTerminal;
    target.appendChild(line);
  }
  if (logs.length) {
    pythonTerminal.scrollTop = pythonTerminal.scrollHeight;
    consoleTerminal.scrollTop = consoleTerminal.scrollHeight;
  }
}

async function poll() {
  try {
    const state = await api(`/api/state?since=${lastLogId}`);
    appendLogs(state.logs);
    runStatus.textContent = ({idle:'空闲', running:'运行中', stopping:'停止中', passed:'程序通过', failed:'程序失败'})[state.status] || state.status;
    runStatus.className = `run-status ${state.status}`;
    stopButton.disabled = !['running', 'stopping'].includes(state.status);
    document.querySelectorAll('.run-test').forEach(button => button.disabled = state.status === 'running' || state.status === 'stopping');
    currentCommand.textContent = state.command ? state.command.join(' ') : '尚未运行测试';
    visualResult.textContent = state.visual_result || '未标记';
    const artifactPanel = document.getElementById('artifactPanel');
    if (state.artifact) {
      document.getElementById('artifactImage').src = state.artifact.url;
      document.getElementById('artifactLink').href = state.artifact.url;
      artifactPanel.hidden = false;
    } else {
      artifactPanel.hidden = true;
    }
  } catch (error) {
    runStatus.textContent = `服务器错误: ${error.message}`;
  } finally {
    setTimeout(poll, 400);
  }
}

async function checkStatus() {
  const port = Number(document.getElementById('netconport').value);
  const title = encodeURIComponent(document.getElementById('windowTitle').value);
  const status = await api(`/api/portal-status?host=127.0.0.1&port=${port}&title=${title}`);
  const windowBadge = document.getElementById('windowStatus');
  const consoleBadge = document.getElementById('consoleStatus');
  windowBadge.textContent = `窗口 ${status.window ? 'OK' : '失败'}`;
  consoleBadge.textContent = `Console ${status.console ? 'OK' : '失败'}`;
  windowBadge.className = `badge ${status.window ? 'ok' : 'bad'}`;
  consoleBadge.className = `badge ${status.console ? 'ok' : 'bad'}`;
}

stopButton.onclick = () => api('/api/stop', {method:'POST', body:'{}'}).catch(error => alert(error.message));
document.getElementById('clearLogs').onclick = async () => {
  await api('/api/clear', {method:'POST', body:'{}'});
  pythonTerminal.innerHTML = '';
  consoleTerminal.innerHTML = '';
  lastLogId = 0;
};
document.getElementById('checkStatus').onclick = () => checkStatus().catch(error => alert(error.message));
document.querySelectorAll('[data-result]').forEach(button => {
  button.onclick = () => api('/api/visual-result', {
    method:'POST', body:JSON.stringify({result:button.dataset.result}),
  }).catch(error => alert(error.message));
});

api('/api/tests').then(data => { tests = data; renderTests(); checkStatus(); poll(); });
