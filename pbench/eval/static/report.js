
const data = JSON.parse(document.getElementById('payload').textContent);
const TITLES = {progress: 'Progress over game time', call_progress: 'Progress over model calls',
  task: 'Completion', outcome: 'Run endings', resources: 'Resource efficiency', time: 'Time accounting',
  usage: 'Model usage', costs: 'Cost accounting', budget: 'Budget utilization', information: 'Information coverage',
  effort: 'Movement & view effort', penalty: 'Game penalties', memory: 'Notebook memory', friction: 'Output protocol & grounding',
  runs: 'Map reports', service_health: 'Service reliability', integrity: 'Data integrity', coverage: 'Coverage',
  attempt_usage: 'Attempt history', run: 'Run metadata'};
const deferredTables = [];
let navigationObserver = null;
const COMPARISON_COLORS = ['#2563eb', '#d97706', '#7c3aed', '#0891b2', '#e11d48', '#16a34a', '#475569', '#9333ea', '#a16207'];

function esc(value) {
  return String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function isPlainObject(value) {
  return value && typeof value === 'object' && !Array.isArray(value);
}

function familyClass(name) {
  return String(name || '').replace(/[^a-zA-Z0-9_-]/g, '_');
}

function isOneTargetMetric(key) {
  const normalized = String(key || '').toLowerCase();
  if (!normalized) return false;
  if (normalized === 'success' || normalized.endsWith('/success')) return true;
  return (
    normalized.includes('normalized') ||
    normalized.endsWith('rate') ||
    normalized.endsWith('/rate') ||
    normalized.endsWith('ratio') ||
    normalized.endsWith('/ratio') ||
    normalized.includes('score_to_progress') ||
    normalized.endsWith('score') ||
    normalized.endsWith('/score')
  );
}

function scoreClass(value, key) {
  if (!isOneTargetMetric(key)) return '';
  if (value === true) return 'good';
  if (value === false) return 'bad';
  if (typeof value !== 'number' || !Number.isFinite(value)) return '';
  return value >= 0.999999 ? 'good' : 'bad';
}

function formatNumber(value) {
  return new Intl.NumberFormat('en-US', {maximumSignificantDigits: 6}).format(value);
}

function axisNumber(value) {
  return new Intl.NumberFormat('en-US', {notation: 'compact', maximumSignificantDigits: 3}).format(value);
}

function duration(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'Unavailable';
  const seconds = Math.round(value), hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60);
  return hours ? `${hours}h ${minutes}m` : minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

function money(value) {
  return typeof value === 'number' && Number.isFinite(value) ? `$${value.toFixed(value < 1 ? 4 : 2)}` : 'Unavailable';
}

function formatValue(value, key = '') {
  const cls = scoreClass(value, key);
  if (value === null || value === undefined) return '<span class="pill">unavailable</span>';
  if (typeof value === 'boolean') {
    const boolClass = cls || (value ? 'good' : 'bad');
    return `<span class="value-chip ${boolClass}">${value ? 'true' : 'false'}</span>`;
  }
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return esc(value);
    const text = formatNumber(value);
    if (cls) return `<span class="value-chip ${cls}">${esc(text)}</span>`;
    return `<span class="num">${esc(text)}</span>`;
  }
  if (typeof value === 'string') return esc(value);
  return `<code>${esc(JSON.stringify(value))}</code>`;
}

function flatten(value, prefix = '') {
  const rows = [];
  if (!isPlainObject(value)) return rows;
  for (const [key, item] of Object.entries(value)) {
    const path = prefix ? `${prefix}/${key}` : key;
    if (isPlainObject(item)) rows.push(...flatten(item, path));
    else rows.push([path, item]);
  }
  return rows;
}

function tableFromRows(rows, headers = ['key', 'value']) {
  if (!rows.length) return '<div class="empty">No values</div>';
  return `<table><thead><tr>${headers.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>` +
    rows.map(row => '<tr>' + row.map((cell, i) => `<td class="${i === 0 ? 'key' : ''}">${i === 0 ? esc(cell) : formatValue(cell, row[0])}</td>`).join('') + '</tr>').join('') +
    '</tbody></table>';
}

function arrayTable(items) {
  if (!Array.isArray(items) || !items.length) return '<div class="empty">No series rows</div>';
  const columns = [...new Set(items.flatMap(item => isPlainObject(item) ? Object.keys(item) : ['value']))];
  return `<table><thead><tr>${columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>` +
    items.map(item => `<tr>${columns.map(c => {
      const value = isPlainObject(item) ? item[c] : item;
      const link = c === 'report_href' && typeof value === 'string' && /^(?:partial-)?reports\/[^/?#]+\.html$/.test(value);
      return `<td>${link ? `<a href="${esc(value)}">Open report</a>` : formatValue(value, c)}</td>`;
    }).join('')}</tr>`).join('') +
    '</tbody></table>';
}

function deferredTable(value, label) {
  const index = deferredTables.push(value) - 1;
  return `<details data-table="${index}"><summary>${esc(label)}</summary><div class="table-scroll"></div></details>`;
}

function valueAt(row, key) {
  const value = row[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function renderLegend(series, interactive = false) {
  return `<div class="legend">${series.map((s, index) => interactive
    ? `<button type="button" class="legend-item series-toggle" data-series-index="${index}" aria-pressed="true" style="color:${s.color}"><span class="swatch"></span>${esc(s.label)}</button>`
    : `<span class="legend-item" style="color:${s.color}"><span class="swatch"></span>${esc(s.label)}</span>`).join('')}</div>`;
}

function renderLineChart(rows, series, options = {}) {
  if (!series.length) return '<div class="empty">Chart unavailable: no recorded coordinates.</div>';
  const xKey = options.xKey || 'rank';
  const prepared = series.map(item => ({...item, points: (item.rows || rows || [])
    .filter(row => typeof row[xKey] === 'number' && Number.isFinite(row[xKey]))
    .slice().sort((a, b) => a[xKey] - b[xKey])}));
  const points = prepared.flatMap(item => item.points);
  if (!points.length) return '';

  const width = 720, height = 280, pad = 56;
  const xs = points.map(row => row[xKey]);
  const xMin = xs.reduce((a, b) => Math.min(a, b), Infinity);
  const xMax = xs.reduce((a, b) => Math.max(a, b), -Infinity);
  let yValues = [];
  for (const item of prepared) {
    for (const row of item.points) {
      const value = valueAt(row, item.key);
      if (value !== null) yValues.push(value);
    }
  }
  if (!yValues.length) return '<div class="empty">Chart unavailable: values are unknown. See coverage and diagnostics.</div>';
  let yMin = options.yMin;
  let yMax = options.yMax;
  if (typeof yMin !== 'number') yMin = yValues.reduce((a, b) => Math.min(a, b), 0);
  if (typeof yMax !== 'number') yMax = yValues.reduce((a, b) => Math.max(a, b), -Infinity);
  if (yMax === yMin) yMax = yMin + 1;

  const xScale = x => xMax === xMin ? width / 2 : pad + ((x - xMin) / (xMax - xMin)) * (width - pad * 2);
  const yScale = y => height - pad - ((y - yMin) / (yMax - yMin)) * (height - pad * 2);
  const paths = prepared.map((item, seriesIndex) => {
    let previous = null;
    const commands = [], dots = [];
    for (const [index, row] of item.points.entries()) {
      const y = valueAt(row, item.key), x = row[xKey];
      if (y === null) { previous = null; continue; }
      const sx = xScale(x).toFixed(1), sy = yScale(y).toFixed(1);
      commands.push(previous === null ? `M ${sx} ${sy}` : options.step ? `H ${sx} V ${sy}` : `L ${sx} ${sy}`);
      previous = y;
      // Keep every path coordinate, but bound marker DOM size for full suites.
      if (options.scatter || index % Math.max(1, Math.ceil(item.points.length / 200)) === 0 || index === item.points.length - 1) {
        const color = options.scatter ? (row.completed ? 'var(--good)' : 'var(--amber)') : item.color;
        const evidence = ['count', 'reached_count', 'reached_rate', 'value_rate', 'n']
          .filter(key => valueAt(row, key) !== null).map(key => `${key}=${row[key]}`).join(', ');
        dots.push(`<circle cx="${sx}" cy="${sy}" r="${options.scatter ? 3 : 1.4}" stroke="none" fill="${color}"><title>${esc(row.map || '')} ${esc(item.label)} ${esc(options.xLabel || xKey)}=${x} value=${y}${evidence ? ', ' + esc(evidence) : ''}</title></circle>`);
      }
    }
    const d = commands.join(' ');
    return `<g data-plot-series="${seriesIndex}" fill="${item.color}" stroke="${item.color}">${options.scatter ? '' : `<path d="${d}" fill="none" stroke-width="1.35"/>`}${dots.join('')}</g>`;
  }).join('');

  const xLabel = options.xLabel || xKey;
  const yLabel = options.yLabel || 'value';
  const grid = [0, 0.25, 0.5, 0.75, 1].map(fraction => {
    const x = xMin + fraction * (xMax - xMin), y = yMin + fraction * (yMax - yMin);
    return `<line x1="${pad}" y1="${yScale(y)}" x2="${width - pad}" y2="${yScale(y)}" stroke="#e4e7ec"/>
      <text x="${pad - 8}" y="${yScale(y) + 4}" text-anchor="end" fill="#667085" font-size="11">${axisNumber(y)}</text>
      <text x="${xScale(x)}" y="${height - pad + 18}" fill="#667085" font-size="11" text-anchor="middle">${axisNumber(x)}</text>`;
  }).join('');
  const legend = options.scatter ? renderLegend([{label: 'Completed map', color: 'var(--good)'}, {label: 'Not completed', color: 'var(--amber)'}]) : renderLegend(series, true);
  return `${legend}<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(yLabel)} by ${esc(xLabel)}">
    ${grid}
    <line x1="${pad}" y1="${height - pad}" x2="${width - pad}" y2="${height - pad}" stroke="#98a2b3"/>
    <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${height - pad}" stroke="#98a2b3"/>
    <text x="${pad}" y="20" fill="#667085" font-size="12">${esc(yLabel)}</text>
    <text x="${width / 2}" y="${height - 8}" text-anchor="middle" fill="#667085" font-size="12">${esc(xLabel)}</text>
    ${paths}
  </svg>`;
}

function renderProgressChart(curve) {
  if (!Array.isArray(curve) || curve.length < 2) return '';
  const points = curve
    .filter(p => typeof p.t === 'number' && typeof p.normalized === 'number')
    .sort((a, b) => a.t - b.t);
  if (points.length < 2) return '';
  const width = 900, height = 230, pad = 34;
  const maxT = Math.max(...points.map(p => p.t), 1);
  const stepped = [];
  for (const p of points) {
    const x = pad + (p.t / maxT) * (width - pad * 2);
    const y = height - pad - (p.normalized * (height - pad * 2));
    if (!stepped.length) stepped.push(`M ${pad} ${(height - pad).toFixed(1)}`, `L ${x.toFixed(1)} ${(height - pad).toFixed(1)}`, `L ${x.toFixed(1)} ${y.toFixed(1)}`);
    else {
      const previous = stepped[stepped.length - 1].split(' ');
      const previousY = previous[2];
      stepped.push(`L ${x.toFixed(1)} ${previousY}`, `L ${x.toFixed(1)} ${y.toFixed(1)}`);
    }
  }
  stepped.push(`L ${width - pad} ${stepped[stepped.length - 1].split(' ')[2]}`);
  const path = stepped.join(' ');
  const dots = points.map(p => {
    const x = pad + (p.t / maxT) * (width - pad * 2);
    const y = height - pad - (p.normalized * (height - pad * 2));
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3"><title>t=${p.t}, progress=${p.normalized}</title></circle>`;
  }).join('');
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Progress over time">
    <line x1="${pad}" y1="${height - pad}" x2="${width - pad}" y2="${height - pad}" stroke="#98a2b3"/>
    <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${height - pad}" stroke="#98a2b3"/>
    <text x="${pad}" y="20" fill="#667085" font-size="12">normalized progress</text>
    <text x="${width - pad}" y="${height - 8}" text-anchor="end" fill="#667085" font-size="12">time: ${maxT.toFixed(1)}s</text>
    <path d="${path}" fill="none" stroke="var(--accent)" stroke-width="3"/>
    <g fill="var(--accent)">${dots}</g>
  </svg>`;
}

function renderSeriesChart(family, seriesName, seriesValue) {
  if (family === 'progress' && seriesName === 'time_curve') return renderProgressChart(seriesValue);
  if (family === 'effort' && seriesName === 'first_progress_events') {
    return ['path', 'view'].map(key => renderLineChart(seriesValue, [
      {key, label: key + ' (current life)', color: 'var(--amber)'}
    ], {xKey: 'rank', xLabel: 'stage', yLabel: key === 'path' ? 'Source units' : 'degrees'})).join('');
  }
  if (family === 'penalty' && seriesName === 'first_progress_penalties') {
    return renderLineChart(seriesValue, [
      { key: 'portal_spawned_count', label: 'portal', color: 'var(--violet)' },
      { key: 'cube_fizzled_count', label: 'cube', color: 'var(--rose)' },
    ], { xKey: 'rank', xLabel: 'stage', yLabel: 'penalty' });
  }
  return '';
}

function getMetric(dataPath) {
  return dataPath.split('/').reduce((cur, key) => cur && cur[key], data);
}

function renderSummary() {
  if (data._report?.kind === 'comparison') {
    renderComparisonSummary();
    return;
  }
  const suite = data._report?.kind === 'suite';
  if (suite) document.querySelector('h1').textContent = data._report?.model_name ? `PBench · ${data._report.model_name}` : 'PBench Suite Report';
  const success = getMetric('task/metrics/success');
  const complete = getMetric('integrity/metrics/complete');
  const partial = data._report?.partial === true;
  const status = document.getElementById('status');
  status.textContent = suite ? (partial ? 'partial snapshot' : complete ? 'audit complete' : 'audit incomplete') : success === true ? 'success' : success === false ? 'failed' : 'unknown';
  status.classList.toggle('good', suite ? complete === true && !partial : success === true);
  status.classList.toggle('bad', suite ? complete === false : success === false);

  document.getElementById('paths').innerHTML = (suite ? [
    `suite_id: ${esc(data.run_id || '')}`,
  ] : [
    `run_id: ${esc(data.run_id || '')}`,
    `map_id: ${esc(data.map_id || '')}`,
    `session: ${esc(data.session_path || '')}`,
  ]).map(x => `<div>${x}</div>`).join('');

  document.getElementById('notes').innerHTML = (data._report?.notes || []).map(esc).join('<br>');
  const overview = data._report?.overview || {};
  const batchElapsed = overview.batch_wall_seconds;
  const elapsed = suite ? (batchElapsed ?? overview.selected_map_wall_seconds) : overview.selected_map_wall_seconds;
  const percent = value => typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : typeof value === 'boolean' ? value ? 'Yes' : 'No' : 'Unavailable';
  const tiles = [
    [suite ? (batchElapsed == null ? 'Total map time (parallel sum)' : 'Total batch execution time') : 'Total run time', duration(elapsed),
      suite ? (batchElapsed == null ? 'Selected runs summed · batch elapsed unavailable' : 'Actual execution across invocations · excludes idle gaps') : 'Wall clock · includes model & environment', 'var(--cyan)'],
    ['Total reported API cost', money(overview.reported_cost_usd),
      `${overview.cost_incomplete ? 'Incomplete billing · reported subtotal' : 'Complete reported billing'} · ${overview.cost_scope || ''}`, 'var(--amber)'],
    ['Final progress', percent(overview.final_progress), 'Pooled milestone completion', 'var(--blue)'],
    [suite ? 'Success rate' : 'Completed', percent(overview.success_rate),
      suite ? `${getMetric('task/metrics/success_count') ?? '—'} completed / ${getMetric('task/metrics/n') ?? '—'} evaluated` : 'Selected map outcome', 'var(--good)'],
  ];
  document.getElementById('summary').innerHTML = tiles.map(([label, value, detail, color]) =>
    `<div class="tile" style="--tile-color:${color}"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div><div class="tile-detail">${esc(detail)}</div></div>`).join('');
  const context = [];
  if (suite) context.push(`${getMetric('coverage/metrics/valid') ?? getMetric('integrity/metrics/collected_map_runs') ?? '—'} / ${getMetric('coverage/metrics/planned') ?? getMetric('integrity/metrics/planned_map_runs') ?? '—'} planned maps valid`);
  if (suite) context.push(`Selected maps: ${duration(overview.selected_map_wall_seconds)} cumulative wall time (parallel sum)`);
  if (data._report?.snapshot_at) {
    const date = new Date(data._report.snapshot_at);
    context.push(`Snapshot ${Number.isNaN(date.getTime()) ? data._report.snapshot_at : new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hour12: false}).format(date) + ' (UTC+8)'}`);
  }
  document.getElementById('context').innerHTML = context.map(value => `<span>${esc(value)}</span>`).join('');
  const alerts = [];
  if (suite && partial) alerts.push('Partial results: scores describe only the evaluated maps.');
  if (suite && batchElapsed == null) alerts.push('Batch elapsed time is unavailable in this snapshot; the first card shows cumulative map time, not parallel elapsed time.');
  if (overview.failed_requests_with_unknown_usage > 0) alerts.push(`${overview.failed_requests_with_unknown_usage} failed requests have unknown usage. Reported cost excludes unknown charges.`);
  const transport = getMetric('service_health/metrics/transport_failed_decisions');
  if (transport > 0) alerts.push(`${transport} decisions affected by transport failures. See service diagnostics before interpreting performance.`);
  document.getElementById('alerts').innerHTML = alerts.map(value => `<div class="alert">${esc(value)}</div>`).join('');
}

function renderBarChart(rows, series, options = {}) {
  const field = series[0];
  if (!field) return '';
  const known = rows.filter(row => valueAt(row, field.key) !== null);
  if (!known.length) return '<div class="empty">No recorded values.</div>';
  const max = options.yMax || Math.max(1, ...known.map(row => row[field.key]));
  const formatted = value => options.format === 'usd' ? money(value) : options.format === 'duration' ? duration(value)
    : options.yMax === 1 ? `${(value * 100).toFixed(1)}%` : axisNumber(value);
  return `<div class="bar-chart" role="img" aria-label="${esc(options.yLabel || 'Values')}">${rows.map(row => {
    const value = valueAt(row, field.key);
    return `<div class="bar-row" title="${esc(row.label)}: ${value === null ? 'Unavailable' : esc(value)}"><span>${esc(row.label)}</span><div class="bar-track"><div style="width:${value === null ? 0 : Math.max(0, Math.min(100, value / max * 100))}%;background:${row.color || field.color}"></div></div><strong>${value === null ? '—' : esc(formatted(value))}</strong></div>`;
  }).join('')}</div>`;
}

function renderChart(chart, anchor = '') {
  const plot = chart.kind === 'bar' ? renderBarChart(chart.rows, chart.series, chart.options)
    : renderLineChart(chart.rows, chart.series, {...chart.options, scatter: chart.kind === 'scatter'});
  const coordinates = chart.rows?.length ? chart.rows : chart.series.flatMap(item => (item.rows || []).map(row => ({batch: item.label, ...row})));
  const content = `<h3>${esc(chart.title)}</h3>${plot}<p class="chart-note">${esc(chart.note || '')}</p>${deferredTable(coordinates, 'Coordinates & exact values')}`;
  const hasValues = chart.series?.some(item => (item.rows || chart.rows || []).some(row => valueAt(row, item.key) !== null));
  const attributes = anchor ? `id="${esc(anchor)}" data-nav-target` : '';
  return chart.collapsed || !hasValues ? `<details ${attributes} class="chart-detail"><summary>${esc(chart.title)}${hasValues ? '' : ' · unavailable'}</summary>${content}</details>` : `<article ${attributes} class="chart-card${chart.wide ? ' chart-wide' : ''}">${content}</article>`;
}

function renderFamily(name, record) {
  const parts = [];
  if (record.charts?.length) parts.push(`<div class="chart-grid">${record.charts.map((chart, index) => renderChart(chart, `chart-${name}-${index}`)).join('')}</div>`);
  if (record.metrics && Object.keys(record.metrics).length) parts.push(deferredTable(record.metrics, 'Detailed metrics'));
  if (record.metadata) parts.push(deferredTable(record.metadata, 'Metadata'));
  if (record.series) {
    for (const [seriesName, seriesValue] of Object.entries(record.series)) {
      const chart = record.charts ? '' : renderSeriesChart(name, seriesName, seriesValue);
      const links = name === 'runs' && Array.isArray(seriesValue) ? `<div class="map-links">${seriesValue.map(row =>
        typeof row.report_href === 'string' && /^(?:partial-)?reports\/[^/?#]+\.html$/.test(row.report_href)
          ? `<a href="${esc(row.report_href)}"><span class="map-dot ${row.completed ? 'completed' : ''}"></span>${esc(row.map)}<span>Open →</span></a>` : '').join('')}</div>` : '';
      parts.push(`<div>${links}${chart}${deferredTable(seriesValue, name === 'runs' ? 'Full per-map metrics table' : `Recorded series: ${seriesName}`)}</div>`);
    }
  }
  if (record.diagnostics && Object.keys(record.diagnostics).length) {
    parts.push(`<details><summary>Diagnostics</summary><pre>${esc(JSON.stringify(record.diagnostics, null, 2))}</pre></details>`);
  }
  const body = `<div class="section-body">${parts.join('') || '<div class="empty">No record</div>'}</div>`;
  const hasChart = (record.charts || []).some(chart => !chart.collapsed && chart.series?.some(item => (item.rows || chart.rows || []).some(row => valueAt(row, item.key) !== null)));
  if (!hasChart && name !== 'runs') return `<details id="${esc(name)}" data-nav-target class="metric-family"><summary>${esc(record.title || TITLES[name] || name)}<span class="pill">Details</span></summary>${body}</details>`;
  return `<section id="${esc(name)}" data-nav-target class="${familyClass(name)}"><h2>${esc(record.title || TITLES[name] || name)}</h2>${body}</section>`;
}

function render() {
  renderSummary();
  const families = Object.keys(data).filter(name => name !== '_report' && isPlainObject(data[name]));
  const categories = data._report?.categories || [{id: 'performance', title: 'Evaluation', families}];
  const groups = categories.map(category => ({...category,
    names: [...category.families.filter(name => families.includes(name)),
      ...families.filter(name => data[name].category === category.id && !category.families.includes(name))]})).filter(group => group.names.length);
  const comparisonHref = data._report?.comparison_href;
  const comparisonLink = typeof comparisonHref === 'string' && !comparisonHref.includes(':') && !comparisonHref.startsWith('/') && comparisonHref.endsWith('.html')
    ? `<a href="${esc(comparisonHref)}">Compare batch IDs ↗</a>` : '';
  document.getElementById('nav').innerHTML = `<div class="nav-title">Quick navigation</div><a class="nav-overview" href="#overview">↑ Overview</a>${data._report?.kind === 'comparison' ? '<a href="#batch-selector">Choose batch IDs</a>' : comparisonLink}` + groups.map(group =>
    `<div class="nav-group"><a class="nav-category" href="#category-${esc(group.id)}">${esc(group.title)}</a>${group.names.map(name => {
      const charts = data[name].charts || [];
      return `<a class="nav-family" href="#${esc(name)}">${esc(data[name].title || TITLES[name] || name)}</a>` + (charts.length > 1 ? charts.map((chart, index) => `<a class="nav-chart" href="#chart-${esc(name)}-${index}">${esc(chart.title)}</a>`).join('') : '');
    }).join('')}</div>`).join('');
  document.getElementById('families').innerHTML = groups.map(group => {
    const content = group.names.map(name => renderFamily(name, data[name])).join('');
    return group.collapsed ? `<details id="category-${esc(group.id)}" data-nav-target class="diagnostics-group"><summary>${esc(group.title)}<span class="pill">Expand diagnostics</span></summary>${content}</details>`
      : `<div id="category-${esc(group.id)}" data-nav-target class="category"><div class="category-heading">${esc(group.title)}</div>${content}</div>`;
  }).join('');
  document.querySelectorAll('details[data-table]').forEach(element => {
    element.addEventListener('toggle', () => {
      if (!element.open || element.dataset.loaded) return;
      const value = deferredTables[Number(element.dataset.table)];
      element.querySelector('.table-scroll').innerHTML = Array.isArray(value) ? arrayTable(value) : tableFromRows(flatten(value));
      element.dataset.loaded = 'true';
    });
  });
  setupNavigation();
  document.querySelectorAll('.series-toggle').forEach(button => button.addEventListener('click', () => {
    const visible = button.getAttribute('aria-pressed') === 'true';
    button.setAttribute('aria-pressed', String(!visible));
    const plot = button.closest('.chart-card, .chart-detail')?.querySelector(`[data-plot-series="${button.dataset.seriesIndex}"]`);
    if (plot) plot.style.display = visible ? 'none' : '';
  }));
}

function setupNavigation() {
  navigationObserver?.disconnect();
  const nav = document.getElementById('nav');
  function activate(id) {
    nav.querySelectorAll('a').forEach(link => {
      if (link.hash === `#${id}`) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
  }
  nav.onclick = event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link) return;
    const target = document.getElementById(link.hash.slice(1));
    if (!target) return;
    event.preventDefault();
    for (let parent = target; parent; parent = parent.parentElement) {
      if (parent.tagName === 'DETAILS') parent.open = true;
    }
    history.replaceState(null, '', link.hash);
    target.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
    activate(target.id);
  };
  navigationObserver = new IntersectionObserver(entries => {
    const visible = entries.filter(entry => entry.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
    if (visible.length) activate(visible[0].target.id);
  }, {rootMargin: '-5% 0px -65% 0px', threshold: 0});
  document.querySelectorAll('[data-nav-target]').forEach(target => navigationObserver.observe(target));
}

if (data._report?.research) {
  const params = new URLSearchParams(location.search);
  const research = data._report.research;
  const difficulty = Object.hasOwn(research.cohorts, params.get('difficulty')) ? params.get('difficulty') : research.activeDifficulty;
  const group = research.groups.some(item => item.id === params.get('group')) ? params.get('group') : research.activeGroup;
  activateResearchView(difficulty, group);
}
else if (data._report?.kind === 'comparison') initializeComparison();
else render();
document.getElementById('download').addEventListener('click', () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a');
  link.href = url; link.download = 'pbench-report.json'; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
