const $ = (id) => document.getElementById(id);
let busy = false;
let requesting = false;
let lastRun = null;
let lastImage = null;
let initialized = false;

function formatAction(action) {
  const segments = action.arguments.segments.map((segment) => `      ${JSON.stringify(segment)}`).join(",\n");
  return `{\n  "name": ${JSON.stringify(action.name)},\n  "arguments": {\n    "segments": [\n${segments}\n    ]\n  }\n}`;
}

function report(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

function updateEditor() {
  let count = 0;
  let seconds = 0;
  let valid = false;
  try {
    const payload = JSON.parse($("sequence").value);
    const segments = payload.arguments.segments;
    valid = payload.name === "execute_input_sequence" && Array.isArray(segments) && segments.length > 0;
    if (valid) {
      count = segments.length;
      seconds = segments.reduce((sum, segment) => sum + Number(segment.seconds), 0);
      valid = Number.isFinite(seconds) && seconds > 0;
    }
  } catch (_) { /* Incomplete edits remain editable; server validation is authoritative. */ }
  $("summary").textContent = `${count} segments / ${Number.isFinite(seconds) ? seconds.toFixed(2) : "-"} s`;
  $("execute").disabled = busy || requesting || !valid;
  $("generate").disabled = busy || requesting;
  $("sequence").readOnly = busy || requesting;
  $("stop").disabled = !busy;
}

async function request(path, payload) {
  const response = await fetch(path, payload === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

function render(state) {
  busy = state.busy;
  $("status").textContent = state.status.charAt(0).toUpperCase() + state.status.slice(1);
  $("status").dataset.state = state.status;
  $("connection").textContent = `127.0.0.1:${state.netconport}`;
  if (!initialized && state.action) $("sequence").value = formatAction(state.action);
  initialized = true;
  if (state.run_id !== lastRun) {
    lastRun = state.run_id;
    report("");
  }
  $("run-id").textContent = state.run_id ? state.run_id.slice(0, 8) : "";
  $("completed").textContent = state.result?.completed_segments ?? "-";
  $("requested").textContent = state.result ? `${state.result.requested_seconds.toFixed(3)} s` : "-";
  $("elapsed").textContent = state.result ? `${state.result.elapsed_seconds.toFixed(3)} s` : "-";
  $("result").textContent = state.result ? JSON.stringify(state.result, null, 2) : (busy ? "Pending..." : (state.error ? "Execution did not start." : "No execution yet."));
  if (state.error || state.warnings.length) report([state.error, ...state.warnings].filter(Boolean).join("\n"));
  if (state.image_url !== lastImage) {
    lastImage = state.image_url;
    $("frame").hidden = !lastImage;
    $("empty-frame").hidden = Boolean(lastImage);
    if (lastImage) $("frame").src = lastImage;
    else $("frame").removeAttribute("src");
  }
  updateEditor();
}

$("sequence").addEventListener("input", updateEditor);
$("generate").addEventListener("click", async () => {
  requesting = true;
  updateEditor();
  report("");
  try {
    const action = await request("/api/generate", {count: Number($("count").value), include_buttons: $("fire").checked});
    $("sequence").value = formatAction(action);
  } catch (error) { report(error.message); }
  finally { requesting = false; updateEditor(); }
});
$("execute").addEventListener("click", async () => {
  requesting = true;
  updateEditor();
  report("");
  try { render(await request("/api/execute", JSON.parse($("sequence").value))); }
  catch (error) { report(error.message); }
  finally { requesting = false; updateEditor(); }
});
$("stop").addEventListener("click", async () => {
  try { render(await request("/api/stop", {})); }
  catch (error) { report(error.message); }
});

async function poll() {
  try { render(await request("/api/state")); }
  catch (error) { report(error.message); }
  finally { setTimeout(poll, 400); }
}
poll();
