/* Offline comparison controls use prevalidated, embedded batches only. */
function comparisonLabel(batch) {
  return batch.alias || `${batch.model} · ${batch.track} [${batch.id.slice(0, 8)}]`;
}

function comparisonColor(batch) {
  const index = batch.color_index ?? data._report.comparison.batches.findIndex(item => item.id === batch.id);
  return COMPARISON_COLORS[index] || `hsl(${index * 137.5 % 360} 65% 40%)`;
}

function activateResearchView(difficulty, groupId) {
  const research = data._report.research;
  research.activeDifficulty = difficulty;
  research.activeGroup = groupId;
  const cohort = research.cohorts[difficulty];
  const group = research.groups.find(item => item.id === groupId);
  for (const batch of cohort.batches) {
    for (const curve of Object.values(batch.curves)) {
      if (curve.rowSource !== undefined) curve.rows = batch.curve_rows[curve.rowSource];
    }
  }
  const batches = group.aliases
    ? group.aliases.map(alias => cohort.batches.find(batch => batch.alias === alias)).filter(Boolean)
    : cohort.batches;
  data._report.comparison = {...cohort, batches};
  initializeComparison();
}

function selectedComparisonBatches() {
  const comparison = data._report.comparison;
  return comparison.selected.map(id => comparison.batches.find(batch => batch.id === id));
}

function renderComparisonSummary() {
  const batches = selectedComparisonBatches();
  const subsetView = Boolean(data._report.research);
  const count = data._report.comparison.maps.length;
  const budgets = [...new Set(batches.map(batch => `${batch.budget_seconds}s / ${batch.budget_interactions ?? '—'} interactions`))];
  const research = data._report.research;
  document.querySelector('h1').textContent = research
    ? `${research.groups.find(group => group.id === research.activeGroup).title} · ${research.activeDifficulty === 'easy' ? 'Easy85' : 'Medium43'}`
    : 'PBench · Batch comparison';
  document.getElementById('paths').textContent = batches.map(comparisonLabel).join(' · ');
  const status = document.getElementById('status');
  status.textContent = batches.some(batch => batch.partial) ? 'partial comparison' : 'complete comparison';
  const spends = batches.map(batch => batch.overview.reported_cost_usd).filter(value => typeof value === 'number');
  const times = batches.map(batch => subsetView ? batch.overview.selected_map_wall_seconds : batch.overview.batch_wall_seconds).filter(value => typeof value === 'number');
  const costComplete = spends.length === batches.length && batches.every(batch => !batch.overview.cost_incomplete);
  const elapsed = times.length ? [...new Set([Math.min(...times), Math.max(...times)])].map(duration).join(' – ') : 'Unavailable';
  const tiles = [[subsetView ? 'Selected-map wall time sums · range' : 'Batch execution time range', elapsed, subsetView ? 'Parallel map durations summed per experiment; not elapsed batch time' : `${times.length}/${batches.length} batch timers recorded · individual times, not a summed elapsed duration`],
    ['Total reported API cost', spends.length ? money(spends.reduce((sum, value) => sum + value, 0)) : 'Unavailable',
      `${costComplete ? 'Complete reported billing' : 'Incomplete billing · known subtotal'} · ${spends.length}/${batches.length} batches with reported cost · includes recorded retries`],
    ['Compared batches', String(batches.length), 'Separate curves · click legend labels to hide a line'],
    ['Same maps per batch', String(count), 'Map contents, progress denominators and protocol verified']];
  document.getElementById('summary').innerHTML = tiles.map(([label, value, detail], index) =>
    `<div class="tile" style="--tile-color:${COMPARISON_COLORS[index]}"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div><div class="tile-detail">${esc(detail)}</div></div>`).join('');
  document.getElementById('batch-overviews').innerHTML = batches.map(batch => {
    const overview = batch.overview;
    return `<article class="batch-overview" style="--batch-color:${comparisonColor(batch)}"><strong>${esc(comparisonLabel(batch))}</strong><code>${esc(batch.id.slice(0, 8))}</code>
      <div class="batch-spend">${esc(money(overview.reported_cost_usd))}<span>${overview.cost_incomplete ? 'reported subtotal' : 'reported API cost'}</span></div>
      <div class="batch-time">${subsetView ? 'Selected-map wall time sum: ' + esc(duration(overview.selected_map_wall_seconds)) : 'Batch execution: ' + esc(duration(overview.batch_wall_seconds))}</div>
      ${!subsetView && overview.batch_wall_seconds == null ? `<div class="tile-detail">Selected maps: ${esc(duration(overview.selected_map_wall_seconds))} (parallel sum)</div>` : ''}
      <div class="tile-detail">${esc(overview.cost_scope || 'Cost scope unavailable')}</div></article>`;
  }).join('');
  document.getElementById('context').innerHTML = batches.map(batch =>
    `<span><strong>${esc(comparisonLabel(batch))}</strong> · ${batch.valid_maps}/${batch.planned_maps} maps · ${esc(batch.track)}${batch.effort ? ' · ' + esc(batch.effort) : ''} · ${esc(batch.budget_seconds)}s/${esc(batch.budget_interactions ?? '—')} interactions</span>`).join('');
  const alerts = [];
  if (batches.some(batch => batch.partial)) alerts.push('Partial comparison: scores and curves cover the same selected maps, not the full planned batches.');
  if (budgets.length > 1) alerts.push('Budgets differ. Curve endpoints are preserved; values are not extended to another batch’s budget.');
  for (const batch of batches) {
    const health = batch.service_health || {};
    if (health.transport_failed_decisions > 0) alerts.push(`${comparisonLabel(batch)}: ${health.transport_failed_decisions} decisions affected by transport failures; service effects remain in the recorded outcomes.`);
  }
  if (batches.some(batch => batch.overview.cost_incomplete)) alerts.push('Some usage or charges are unknown. Token/cost curves show reported subtotals and may underestimate expenditure.');
  document.getElementById('alerts').innerHTML = alerts.map(message => `<div class="alert">${esc(message)}</div>`).join('');
  document.getElementById('notes').innerHTML = data._report.notes.map(esc).join('<br>');
}

function updateComparison(ids) {
  const comparison = data._report.comparison;
  const resolved = ids.map(input => {
    const matches = comparison.batches.filter(batch => batch.alias === input || batch.id === input || (input.length >= 6 && batch.id.startsWith(input)));
    if (matches.length !== 1) throw new Error(`Batch ID ${input} is not loaded or is ambiguous. Generate a report with that ID to load it.`);
    return matches[0].id;
  });
  if (resolved.length < 2) throw new Error('Choose at least two experiments.');
  if (new Set(resolved).size !== resolved.length) throw new Error('Batch IDs must be distinct.');
  comparison.selected = resolved;
  const batches = selectedComparisonBatches();
  const color = comparisonColor;
  const label = comparisonLabel;
  function overlay(key, title) {
    const available = batches.filter(batch => batch.curves[key]?.rows?.some(row => valueAt(row, batch.curves[key].field) !== null));
    if (!available.length) return null;
    const missing = batches.filter(batch => !available.includes(batch)).map(batch => label(batch));
    return {title, kind: 'line', wide: true, rows: [],
      series: available.map(batch => ({key: batch.curves[key].field, label: label(batch), color: color(batch), rows: batch.curves[key].rows})),
      options: {...available[0].curves[key].options, ...(key === 'tokens_time' ? {yLabel: 'Reported input + output tokens'} : {})},
      note: 'Same map cohort. Each line retains its own coordinates and endpoint. Click a legend label to toggle a line; axes stay fixed. ' +
        (key.includes('tokens') || key.includes('cost') ? 'Resource coordinates are reported subtotals, not complete billing. ' : '') +
        (missing.length ? `No recorded coordinates for: ${missing.join('; ')}.` : '')};
  }
  function comparisonBar(title, values, options, note) {
    return {title, kind: 'bar', rows: batches.map((batch, index) => ({
      label: label(batch), value: values[index], color: color(batch)})),
      series: [{key: 'value', label: title, color: 'var(--blue)'}], options,
      note: note + ' Missing values are shown as unavailable, not zero. Expand coordinates for exact values.'};
  }
  function behaviorFamily(family, title) {
    const definitions = new Map();
    for (const batch of batches) for (const chart of batch.behavior_charts?.[family] || []) {
      if (chart.id) definitions.set(chart.id, chart);
    }
    const charts = [];
    for (const [id, definition] of definitions) {
      const sources = batches.map(batch => batch.behavior_charts?.[family]?.find(chart => chart.id === id));
      if (definition.kind === 'bar') {
        for (const row of definition.rows) {
          const field = definition.series[0].key;
          const values = sources.map(chart => chart ? valueAt(chart.rows.find(item => item.label === row.label) || {}, field) : null);
          if (!values.some(value => value !== null)) continue;
          const combined = comparisonBar(`${definition.title} · ${row.label}`, values, definition.options, definition.note);
          combined.rows = combined.rows.map((point, index) => ({
            ...sources[index]?.rows.find(item => item.label === row.label), ...point}));
          charts.push({...combined, collapsed: definition.collapsed});
        }
      } else {
        for (const field of definition.series) {
          const available = batches.filter((batch, index) => sources[index]?.rows.some(row => valueAt(row, field.key) !== null));
          if (!available.length) continue;
          const missing = batches.filter(batch => !available.includes(batch));
          charts.push({title: definition.title + (definition.series.length > 1 ? ` · ${field.label}` : ''), kind: 'line',
            wide: true, collapsed: definition.collapsed, rows: [], options: definition.options,
            series: available.map(batch => ({key: field.key, label: label(batch), color: color(batch),
              rows: sources[batches.indexOf(batch)].rows})),
            note: definition.note + ' Click legend labels to toggle batches. ' +
              (missing.length ? `No recorded values for: ${missing.map(label).join('; ')}.` : '')});
        }
      }
    }
    return {title, category: 'behavior', charts};
  }
  const performance = [['progress_time', 'Progress versus game time'], ['progress_tokens', 'Progress versus reported tokens'],
    ['progress_cost', 'Progress versus reported API cost'], ['progress_calls', 'Progress versus completed model returns']]
    .map(([key, title]) => overlay(key, title)).filter(Boolean);
  const resources = [['tokens_time', 'Reported tokens over game time'], ['cost_time', 'Reported API cost over game time']]
    .map(([key, title]) => overlay(key, title)).filter(Boolean);
  const spending = comparisonBar('Reported API cost by batch', batches.map(batch => batch.overview.reported_cost_usd),
    {yLabel: 'Reported USD', format: 'usd'},
    'Recorded spending across attempts, including recorded retries. Each batch card states its cost scope; unknown charges are excluded.');
  const subsetView = Boolean(data._report.research);
  const durations = comparisonBar(subsetView ? 'Selected-map wall time sum' : 'Batch execution time', batches.map(batch => subsetView ? batch.overview.selected_map_wall_seconds : batch.overview.batch_wall_seconds),
    {yLabel: 'Seconds', format: 'duration'},
    subsetView ? 'Sum of the selected map-run wall durations, including model requests. Map runs can overlap; this is not elapsed batch time.' : 'Individual execution durations across invocations. Batches may run concurrently; these bars do not establish a combined elapsed time.');
  const outcomes = ['final_progress', 'success_rate'].map(field => ({
    title: field === 'final_progress' ? 'Final milestone progress' : 'Map completion rate', kind: 'bar',
    rows: batches.map(batch => ({label: label(batch), value: batch.overview[field]})),
    series: [{key: 'value', label: field, color: 'var(--blue)'}],
    options: {yMax: 1, yLabel: 'Fraction'}, note: 'Computed on the same selected maps. These are descriptive results without confidence intervals.'}));
  data.comparison_performance = {title: 'Overlay curves', category: 'performance', charts: performance};
  data.comparison_resources = {title: 'Spending, time & resource curves', category: 'resources', charts: [spending, durations, ...resources]};
  data.comparison_performance.charts.push(...outcomes);
  for (const [family, title] of [['information', 'Seen entities & activated triggers'], ['effort', 'Movement & view effort'],
    ['penalty', 'Deaths & game event counts'], ['memory', 'Notebook memory usage & changes']]) {
    data[`comparison_${family}`] = behaviorFamily(family, title);
  }
  data.comparison_details = {title: 'Conditions, coverage & service diagnostics', category: 'diagnostics',
    series: {batches: batches.map(({curves, ...details}) => details)},
    metrics: {maps: comparison.maps, scoring: comparison.scoring,
      interpretation: 'Identical map cohort. Budgets may differ and are labeled. Service degradation is not removed from observed performance.'}};
  deferredTables.length = 0;
  render();
  document.querySelectorAll('[data-batch-checkbox]').forEach(input => { input.checked = resolved.includes(input.value); });
  document.getElementById('batch-ids').value = batches.map(batch => batch.alias || batch.id).join('\n');
  document.getElementById('comparison-error').textContent = '';
}

function initializeComparison() {
  const comparison = data._report.comparison;
  const research = data._report.research;
  const researchControls = research ? `<section class="research-controls"><div class="research-selectors">
    <label>实验划分<select id="research-group">${research.groups.map(group => `<option value="${esc(group.id)}" ${group.id === research.activeGroup ? 'selected' : ''}>${esc(group.title)}</option>`).join('')}</select></label>
    <label>难度地图集<select id="research-difficulty"><option value="easy" ${research.activeDifficulty === 'easy' ? 'selected' : ''}>Easy · 85 张地图</option><option value="medium" ${research.activeDifficulty === 'medium' ? 'selected' : ''}>Medium · 43 张地图</option></select></label></div>
    <p>${esc(research.groups.find(group => group.id === research.activeGroup).description)}<br>按冻结的 difficulty_v3 地图集重新汇总，同一视图各实验使用完全相同的地图。Opus 仅出现在 Medium；Easy 缺测不按零分计。<br>费用仅含该子集选中运行内的请求及重试；并行运行的耗时总和不等于实验墙钟时间。</p></section>` : '';
  document.getElementById('comparison-controls').innerHTML = researchControls + `<details id="batch-selector" data-nav-target class="comparison-controls"><summary>选择实验 alias / batch ID · ${comparison.batches.length} loaded</summary>
    <form id="batch-selection"><label for="batch-ids">实验 alias 或 batch ID（空格、逗号或换行分隔；也支持唯一的 6 位以上 ID 前缀）</label>
    <textarea id="batch-ids" rows="3" spellcheck="false"></textarea>
    <div class="batch-choices">${comparison.batches.map(batch => `<label><input type="checkbox" data-batch-checkbox value="${esc(batch.id)}" checked><span>${esc(comparisonLabel(batch))}<code>${esc(batch.id)}</code></span></label>`).join('')}</div>
    <div class="comparison-actions"><button type="submit">应用对比</button><button type="button" id="select-all-batches">选择当前分组全部实验</button></div>
    <p class="chart-note">This offline page contains ${comparison.batches.length} batches. To load additional IDs, run: python -m pbench.cli.experiments report ID1 ID2 --allow-partial</p>
    <div id="comparison-error" role="alert"></div></form></details>`;
  if (research) {
    document.getElementById('research-group').addEventListener('change', event => activateResearchView(research.activeDifficulty, event.target.value));
    document.getElementById('research-difficulty').addEventListener('change', event => activateResearchView(event.target.value, research.activeGroup));
  }
  function applyText() {
    try { updateComparison(document.getElementById('batch-ids').value.trim().split(/[\s,;,；]+/).filter(Boolean)); }
    catch (error) { document.getElementById('comparison-error').textContent = error.message; }
  }
  document.getElementById('batch-selection').addEventListener('submit', event => { event.preventDefault(); applyText(); });
  document.getElementById('select-all-batches').addEventListener('click', () => updateComparison(comparison.batches.map(batch => batch.id)));
  document.querySelectorAll('[data-batch-checkbox]').forEach(input => input.addEventListener('change', () => {
    document.getElementById('batch-ids').value = [...document.querySelectorAll('[data-batch-checkbox]:checked')].map(item => item.value).join('\n');
  }));
  updateComparison(comparison.batches.map(batch => batch.id));
}
