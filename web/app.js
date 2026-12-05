"use strict";

// ---- tiny API client -------------------------------------------------------
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

const state = {
  view: "projects",
  projects: [],
  projectId: null,
  project: null,
  validationStatus: null,
  selected: null,
  plan: null,
  status: null,
};

const $ = (sel) => document.querySelector(sel);
const el = (html) => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstChild; };
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(t._timer); t._timer = setTimeout(() => (t.hidden = true), 3200);
}

// ---- theme -----------------------------------------------------------------
(function initTheme() {
  const saved = localStorage.getItem("pf-theme");
  if (saved) document.documentElement.dataset.theme = saved;
})();
function toggleTheme() {
  const cur = document.documentElement.dataset.theme;
  const next = cur === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("pf-theme", next); } catch (_) {}
}

// ---- status ----------------------------------------------------------------
async function refreshStatus() {
  try {
    const s = await api("/api/status");
    state.status = s;
    const prov = $("#chip-provider");
    prov.textContent = `${s.active_provider} · ${s.active_model}`;
    prov.className = "chip " + (s.is_language_model ? "ok" : "warn");
    prov.title = s.provider_detail;
    const off = $("#chip-offline");
    off.textContent = s.strict_offline ? "strict offline" : "online-capable";
    off.className = "chip " + (s.strict_offline ? "ok" : "");
  } catch (e) { toast("status: " + e.message); }
}

// ---- data helpers ----------------------------------------------------------
async function loadProjects() { state.projects = (await api("/api/projects")).projects; }
async function openProject(id) {
  const d = await api(`/api/projects/${id}`);
  state.projectId = id; state.project = d.project; state.validationStatus = d.validation_status;
  state.selected = null;
}

// ---- views -----------------------------------------------------------------
const views = {};

views.projects = async () => {
  await loadProjects();
  const c = $("#content"); c.innerHTML = "";
  c.append(el(`<div><h1>Projects</h1><p class="sub">Local, offline project workspace. Your data stays on this machine.</p></div>`));
  const create = el(`<div class="card"><h2>New project</h2>
    <div class="row"><div><label>Name</label><input id="p-name" placeholder="e.g. Ammonia blend unit"/></div>
    <div><label>Description</label><input id="p-desc" placeholder="optional"/></div></div>
    <div class="btn-row"><button class="btn" id="p-create">Create project</button></div></div>`);
  c.append(create);
  create.querySelector("#p-create").onclick = async () => {
    const name = create.querySelector("#p-name").value.trim();
    if (!name) return toast("Name required");
    try { const p = await api("/api/projects", { method: "POST", body: { name, description: create.querySelector("#p-desc").value } });
      toast("Created " + p.id); await openProject(p.id); go("workspace"); }
    catch (e) { toast(e.message); }
  };

  const imp = el(`<div class="card"><h2>Import project</h2>
    <p class="sub">Load a project from a ProcessForge JSON file. It is validated against the typed model and imported under a new id (never overwrites an existing project).</p>
    <div class="btn-row"><input type="file" id="imp-file" accept=".json,.pfproj,application/json"/>
    <button class="btn" id="imp-go">Import</button></div></div>`);
  c.append(imp);
  imp.querySelector("#imp-go").onclick = async () => {
    const f = imp.querySelector("#imp-file").files[0];
    if (!f) return toast("Choose a JSON file first");
    let content;
    try { content = await f.text(); } catch (e) { return toast("Cannot read file: " + e.message); }
    try { const p = await api("/api/projects/import", { method: "POST", body: { content } });
      toast("Imported " + p.id); await openProject(p.id); go("workspace"); }
    catch (e) { toast(e.message); }
  };

  const list = el(`<div class="card"><h2>Saved projects</h2><div class="list" id="p-list"></div></div>`);
  c.append(list);
  const lst = list.querySelector("#p-list");
  if (!state.projects.length) lst.append(el(`<div class="empty">No projects yet. Create one above, or run <code>processforge demo --save</code>.</div>`));
  for (const p of state.projects) {
    const item = el(`<div class="list-item"><b>${esc(p.name)}</b><span class="mono">${esc(p.id)}</span>
      <span class="meta">rev ${p.revision} · ${esc((p.updated_at||"").slice(0,19).replace("T"," "))}</span></div>`);
    item.onclick = async () => { await openProject(p.id); go("workspace"); };
    lst.append(item);
  }
};

function needProject(c) {
  if (state.project) return true;
  c.append(el(`<div class="empty">Open a project from the <b>Projects</b> tab first.</div>`));
  return false;
}

views.workspace = async () => {
  const c = $("#content"); c.innerHTML = "";
  c.append(el(`<div><h1>Flowsheet</h1><p class="sub">${state.project ? esc(state.project.name) + " · rev " + state.project.revision : "no project open"}</p></div>`));
  if (!needProject(c)) return;
  if (state.projectId) await openProject(state.projectId); // refresh

  c.append(buildFlowsheet(state.project));

  const grid = el(`<div class="grid2"></div>`);
  // add equipment
  const kinds = ["pump","tank","heat_exchanger","mixer","splitter","valve","reactor","separator","compressor"];
  const addEq = el(`<div class="card"><h2>Add equipment</h2>
    <label>Kind</label><select id="e-kind">${kinds.map(k=>`<option value="${k}">${k}</option>`).join("")}</select>
    <label>Name</label><input id="e-name" placeholder="optional"/>
    <div class="btn-row"><button class="btn" id="e-add">Add</button></div></div>`);
  addEq.querySelector("#e-add").onclick = async () => {
    try { state.project = await api(`/api/projects/${state.projectId}/equipment`, { method: "POST",
        body: { kind: addEq.querySelector("#e-kind").value, name: addEq.querySelector("#e-name").value } });
      toast("Equipment added"); go("workspace"); } catch (e) { toast(e.message); }
  };
  grid.append(addEq);

  // add stream
  const eqOpts = `<option value="">— plant feed/product —</option>` + state.project.equipment.map(e=>`<option value="${e.id}">${esc(e.id)} (${e.kind})</option>`).join("");
  const addS = el(`<div class="card"><h2>Add stream</h2>
    <div class="row"><div><label>Source</label><select id="s-src">${eqOpts}</select></div>
    <div><label>Target</label><select id="s-tgt">${eqOpts}</select></div></div>
    <div class="row"><div><label>Mass flow</label><input id="s-mf" type="number" step="any" placeholder="e.g. 2.0"/></div>
    <div><label>Unit</label><input id="s-mu" value="kg/s"/></div></div>
    <div class="btn-row"><button class="btn" id="s-add">Add stream</button></div></div>`);
  addS.querySelector("#s-add").onclick = async () => {
    const body = { source: addS.querySelector("#s-src").value || null, target: addS.querySelector("#s-tgt").value || null };
    const mf = addS.querySelector("#s-mf").value;
    if (mf !== "") body.mass_flow = { value: parseFloat(mf), unit: addS.querySelector("#s-mu").value };
    try { state.project = await api(`/api/projects/${state.projectId}/streams`, { method: "POST", body });
      toast("Stream added"); go("workspace"); } catch (e) { toast(e.message); }
  };
  grid.append(addS);
  c.append(grid);

  // streams editor
  if (state.project.streams.length) {
    const sed = el(`<div class="card"><h2>Stream data</h2><div class="list" id="s-list"></div></div>`);
    const sl = sed.querySelector("#s-list");
    for (const s of state.project.streams) {
      const mf = s.mass_flow ? `${s.mass_flow.value} ${s.mass_flow.unit}` : "—";
      const t = s.temperature ? `${(+s.temperature.value).toFixed(2)} ${s.temperature.unit}` : "—";
      const item = el(`<div class="finding ${s.mass_flow?"":"warning"}">
        <div class="title">${esc(s.id)} <span class="mono">${esc(s.source||"feed")} → ${esc(s.target||"product")}</span></div>
        <div class="expl">mass flow ${esc(mf)} · T ${esc(t)}</div>
        <div class="row" style="margin-top:8px">
          <div><input placeholder="mass flow" type="number" step="any" class="ed-mf" value="${s.mass_flow?s.mass_flow.value:""}"/></div>
          <div><input class="ed-mu" value="${s.mass_flow?s.mass_flow.unit:"kg/s"}"/></div>
          <div><input placeholder="temp" type="number" step="any" class="ed-t" value="${s.temperature?s.temperature.value:""}"/></div>
          <div><input class="ed-tu" value="${s.temperature?s.temperature.unit:"degC"}"/></div>
          <div><button class="btn secondary ed-save">Save</button></div>
        </div></div>`);
      item.querySelector(".ed-save").onclick = async () => {
        const body = {};
        const v = item.querySelector(".ed-mf").value, t = item.querySelector(".ed-t").value;
        if (v !== "") body.mass_flow = { value: parseFloat(v), unit: item.querySelector(".ed-mu").value };
        if (t !== "") body.temperature = { value: parseFloat(t), unit: item.querySelector(".ed-tu").value };
        try { state.project = await api(`/api/projects/${state.projectId}/streams/${s.id}`, { method: "PATCH", body });
          toast("Stream updated"); go("workspace"); } catch (e) { toast(e.message); }
      };
      sl.append(item);
    }
    c.append(sed);
  }

  c.append(buildExportCard(state.projectId));
};

function buildExportCard(pid) {
  const base = `/api/projects/${pid}/export`;
  const card = el(`<div class="card"><h2>Export</h2>
    <p class="sub">Reports are drafts for human review — each states its assumptions, units, validation findings, revision, timestamp, and the calculations ProcessForge does not perform.</p>
    <div class="btn-row">
      <a class="btn secondary" href="${base}/streams.csv" download>Streams CSV</a>
      <a class="btn secondary" href="${base}/equipment.csv" download>Equipment CSV</a>
      <a class="btn secondary" href="${base}/flowsheet.svg" download>Flowsheet SVG</a>
      <a class="btn" href="${base}/report.pdf" download>PDF report</a>
      <a class="btn secondary" href="${base}/project.json" download>Project JSON</a>
    </div></div>`);
  return card;
}

function buildFlowsheet(project) {
  const wrap = el(`<div class="card"><h2>Process graph</h2></div>`);
  const eq = project.equipment;
  if (!eq.length) { wrap.append(el(`<div class="empty">No equipment yet — add some below or ask the AI assistant.</div>`)); return wrap; }
  const allZero = eq.every(e => e.position.x === 0 && e.position.y === 0);
  const pos = {};
  eq.forEach((e, i) => pos[e.id] = allZero ? { x: 90 + i * 160, y: 150 } : { x: e.position.x, y: e.position.y });
  const W = Math.max(...Object.values(pos).map(p => p.x)) + 160;
  const H = 300;
  const NW = 112, NH = 52;
  const center = (id) => ({ x: pos[id].x, y: pos[id].y });
  let edges = "";
  for (const s of project.streams) {
    const nd = s.mass_flow ? "" : " nodata";
    if (s.source && s.target && pos[s.source] && pos[s.target]) {
      const a = center(s.source), b = center(s.target);
      edges += `<path class="edge${nd}" d="M ${a.x + NW/2} ${a.y} L ${b.x - NW/2} ${b.y}"/>`;
    } else if (!s.source && s.target && pos[s.target]) {
      const b = center(s.target);
      edges += `<circle class="port" cx="${b.x - NW/2 - 26}" cy="${b.y}" r="4"/><path class="edge${nd}" d="M ${b.x - NW/2 - 26} ${b.y} L ${b.x - NW/2} ${b.y}"/>`;
    } else if (s.source && !s.target && pos[s.source]) {
      const a = center(s.source);
      edges += `<path class="edge${nd}" d="M ${a.x + NW/2} ${a.y} L ${a.x + NW/2 + 26} ${a.y}"/><circle class="port" cx="${a.x + NW/2 + 26}" cy="${a.y}" r="4"/>`;
    }
  }
  let nodes = "";
  for (const e of eq) {
    const p = center(e.id); const sel = state.selected === e.id ? " selected" : "";
    nodes += `<g class="node${sel}" data-id="${e.id}" transform="translate(${p.x - NW/2},${p.y - NH/2})">
      <rect width="${NW}" height="${NH}" rx="8"/>
      <text class="kind" x="10" y="18">${esc(e.kind)}</text>
      <text x="10" y="36">${esc((e.name || e.id).slice(0, 15))}</text></g>`;
  }
  const svg = el(`<svg class="flowsheet" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
    <defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
      <path d="M0,0 L8,3 L0,6 Z" fill="var(--muted)"/></marker></defs>
    ${edges}${nodes}</svg>`);
  svg.querySelectorAll(".node").forEach(n => n.onclick = () => {
    state.selected = n.dataset.id; renderSelected(wrap, project, n.dataset.id);
    svg.querySelectorAll(".node").forEach(x => x.classList.toggle("selected", x.dataset.id === state.selected));
  });
  wrap.append(svg);
  wrap.append(el(`<div class="note">Dashed streams have no mass flow yet. Drag-to-reposition is on the roadmap; layout is auto-generated.</div>`));
  const detail = el(`<div id="sel-detail"></div>`); wrap.append(detail);
  if (state.selected) renderSelected(wrap, project, state.selected);
  return wrap;
}

function renderSelected(wrap, project, id) {
  const e = project.equipment.find(x => x.id === id); if (!e) return;
  const ins = project.streams.filter(s => s.target === id).map(s => s.id).join(", ") || "—";
  const outs = project.streams.filter(s => s.source === id).map(s => s.id).join(", ") || "—";
  const d = wrap.querySelector("#sel-detail");
  d.innerHTML = `<div class="kv"><span class="k">id</span><span class="mono">${esc(e.id)}</span>
    <span class="k">kind</span><span>${esc(e.kind)}</span><span class="k">name</span><span>${esc(e.name||"—")}</span>
    <span class="k">inlets</span><span class="mono">${esc(ins)}</span><span class="k">outlets</span><span class="mono">${esc(outs)}</span></div>`;
}

views.validation = async () => {
  const c = $("#content"); c.innerHTML = "";
  c.append(el(`<div><h1>Validation</h1><p class="sub">Deterministic engine — the authority on supported checks.</p></div>`));
  if (!needProject(c)) return;
  const bar = el(`<div class="card"><div class="btn-row"><button class="btn" id="v-run">Run validation</button>
    <button class="btn secondary" id="v-mb">Mass balance (selected / first)</button></div><div id="v-out"></div></div>`);
  c.append(bar);
  const out = bar.querySelector("#v-out");
  if (state.validationStatus && state.validationStatus.stale)
    out.append(el(`<div class="note">⚠ Last validation is stale: the project changed since (rev ${state.validationStatus.last_revision} → ${state.validationStatus.current_revision}). Re-run.</div>`));
  else if (state.validationStatus && state.validationStatus.validated && state.validationStatus.completeness)
    out.append(el(`<div class="note">Last validation: <b>${esc(String(state.validationStatus.completeness).toUpperCase())}</b> at rev ${state.validationStatus.last_revision}. Re-run to refresh.</div>`));
  bar.querySelector("#v-run").onclick = async () => {
    try {
      const r = await api(`/api/projects/${state.projectId}/validate`, { method: "POST" });
      renderFindings(out, r);
    } catch (e) { toast(e.message); }
  };
  bar.querySelector("#v-mb").onclick = async () => {
    const eqId = state.selected || (state.project.equipment[0] && state.project.equipment[0].id);
    if (!eqId) return toast("No equipment");
    try {
      const mb = await api(`/api/projects/${state.projectId}/mass-balance/${eqId}`);
      out.innerHTML = `<div class="finding ${mb.balanced?"info":"error"}"><div class="title">Mass balance @ ${esc(eqId)} — ${mb.balanced?"balanced":"NOT balanced"}</div>
        <div class="expl">in ${mb.total_in} kg/s · out ${mb.total_out} kg/s · residual ${mb.residual.toExponential(3)} (${(mb.relative_residual*100).toFixed(4)}%)</div>
        ${mb.components.length?`<div class="expl">components: ${mb.components.map(x=>esc(x.component)+" res "+x.residual.toExponential(2)).join(" · ")}</div>`:""}
        ${mb.assumptions.length?`<div class="sugg">assumptions: ${mb.assumptions.map(esc).join("; ")}</div>`:""}</div>`;
    } catch (e) { out.innerHTML = `<div class="finding error"><div class="title">Cannot compute</div><div class="expl">${esc(e.message)}</div></div>`; }
  };
};

const COMPLETENESS = {
  validated:  ["VALIDATED",  "info",    "ok"],
  incomplete: ["INCOMPLETE", "warning", "warning"],
  failed:     ["FAILED",     "error",   "error"],
};
function renderFindings(out, report) {
  const counts = report.findings.reduce((a, f) => (a[f.severity] = (a[f.severity]||0)+1, a), {});
  const comp = report.completeness || (counts.error ? "failed" : "validated");
  const [label, findingCls, badgeCls] = COMPLETENESS[comp] || ["—", "info", "info"];
  out.innerHTML = `<div class="finding ${findingCls}" style="border-left-width:4px">
      <div class="title">Completeness: <b>${label}</b></div>
      <div class="expl">${esc(report.completeness_reason || "")}</div></div>
    <div class="btn-row" style="margin:12px 0">
      <span class="badge ${badgeCls}">${label}</span>
      <span class="badge ${counts.error?'error':'ok'}">${counts.error||0} error</span>
      <span class="badge warning">${counts.warning||0} warning</span>
      <span class="badge info">${counts.info||0} info</span></div>`;

  const checks = report.checks || [];
  const reqSkipped = checks.filter(c => c.required && c.status === "skipped");
  if (reqSkipped.length) {
    const box = el(`<div style="margin-bottom:10px"><h2>Required checks that could not run</h2><div class="list"></div></div>`);
    const list = box.querySelector(".list");
    for (const c of reqSkipped)
      list.append(el(`<div class="finding warning">
        <div class="title">${esc(c.title)} — not evaluated</div>
        <div class="expl">${esc(c.detail)}</div>
        <div class="sugg">missing: <b>${esc((c.missing_inputs||[]).join(", ") || "required inputs")}</b></div></div>`));
    out.append(box);
  }
  if (checks.length) {
    const cc = {passed:0, failed:0, skReq:0, skOpt:0};
    for (const c of checks) { c.status==="passed"?cc.passed++ : c.status==="failed"?cc.failed++ : c.required?cc.skReq++ : cc.skOpt++; }
    out.append(el(`<div class="note">Engineering checks: ${cc.passed} passed · ${cc.failed} failed · ${cc.skReq} required skipped · ${cc.skOpt} optional skipped</div>`));
  }

  if (!report.findings.length) {
    out.append(el(`<div class="finding info"><div class="title">${comp==="validated"?"No findings":"No rule violations"}</div>
      <div class="expl">${comp==="validated"
        ? "All required checks passed. (This does not certify the design.)"
        : "No rule violations — but see completeness above: not every required check ran, so this is not a validated design."}</div></div>`));
    return;
  }
  for (const f of report.findings) {
    out.append(el(`<div class="finding ${esc(f.severity)}">
      <div class="title">${esc(f.title)} <span class="mono" style="color:var(--muted)">${esc(f.entity||"")}</span></div>
      <div class="expl">${esc(f.explanation)}</div>
      ${f.expected?`<div class="sugg">expected: ${esc(f.expected)}</div>`:""}
      ${f.suggestion?`<div class="sugg"><b>→</b> ${esc(f.suggestion)}</div>`:""}
      ${f.reference?`<div class="sugg" style="color:var(--muted)">ref: ${esc(f.reference)}</div>`:""}</div>`));
  }
}

views.assistant = async () => {
  const c = $("#content"); c.innerHTML = "";
  const lm = state.status && state.status.is_language_model;
  c.append(el(`<div><h1>AI Assistant</h1><p class="sub">${state.status ? esc(state.status.active_provider)+" · "+esc(state.status.active_model) : ""}${lm?"":" (deterministic planner — not a language model)"}</p></div>`));
  if (!needProject(c)) return;
  const box = el(`<div class="card">
    ${lm?"":`<div class="note">No local model detected. A rule-based offline planner will run. It understands: create equipment, connect in series, validate. Install Ollama + a model for free-form requests.</div>`}
    <label>Request</label>
    <textarea id="ai-req" placeholder="Create a flowsheet with a feed tank, pump, heat exchanger and product tank. Connect them and validate.">Create a flowsheet with a feed tank, pump, heat exchanger and product tank. Connect them and validate.</textarea>
    <div class="btn-row"><button class="btn" id="ai-plan">Plan changes</button></div>
    <div id="ai-out"></div></div>`);
  c.append(box);
  box.querySelector("#ai-plan").onclick = async () => {
    const req = box.querySelector("#ai-req").value.trim(); if (!req) return;
    state.planRequest = req;
    const out = box.querySelector("#ai-out"); out.innerHTML = `<div class="note">Planning…</div>`;
    try { state.plan = await api(`/api/projects/${state.projectId}/agent/plan`, { method: "POST", body: { request: req } });
      renderPlan(out, state.plan); } catch (e) { out.innerHTML = `<div class="finding error"><div class="expl">${esc(e.message)}</div></div>`; }
  };
};

const PROV_META = {
  user_provided:     ["user-provided", "#16a34a"],
  derived_verified:  ["derived ✓",     "#2563eb"],
  derived_unverified:["derived ⚠",     "#d97706"],
  assumption:        ["assumption",     "#7c3aed"],
  unknown:           ["missing",        "#6b7280"],
  unsupported_ai:    ["AI-invented",    "#dc2626"],
};
function provBadge(p) {
  const [label, color] = PROV_META[p] || [p, "#6b7280"];
  return `<span class="prov-badge" style="background:${color}">${esc(label)}</span>`;
}

const uvStr = (uv) => (uv ? `${(+uv.value).toFixed(2)} ${uv.unit}` : "—");

// Deterministic reconciliations: show the model's original value, the deterministic
// solver's authoritative value, and whether it will survive the provenance gate — so
// the engineer sees it is a system calculation, not an LLM result, before approving.
function renderReconciliations(out, recs) {
  if (!recs || !recs.length) return;
  const wrap = el(`<div style="margin-top:14px"><h2>Deterministic reconciliations (${recs.length})</h2>
    <p class="sub">Where the model left an outlet unknown or set a value that fails verification, the deterministic engine — not the model — computes the authoritative outlet. The model's original value is preserved; configurations the engine cannot model are reported, never guessed.</p>
    <div class="list" id="recon-list"></div></div>`);
  const rl = wrap.querySelector("#recon-list");
  for (const r of recs) {
    if (r.status === "corrected") {
      const kept = r.will_persist !== false;
      const rows = (r.reconciled_properties || []).map((p) =>
        `<div class="expl"><span class="mono">${esc(r.outlet)}.${esc(p)}</span>: model <b>${esc(uvStr(r.model_values && r.model_values[p]))}</b> → solver <b>${esc(uvStr(r.solver_values && r.solver_values[p]))}</b></div>`).join("");
      rl.append(el(`<div class="finding ${kept ? "info" : "warning"}">
        <div class="title">${esc(r.node)} <span class="mono" style="color:var(--muted)">${esc(r.kind || "")}</span> — deterministic correction ${kept ? "✓ keeps on apply" : "⚠ will be stripped on apply"}</div>
        ${rows}
        ${r.note ? `<div class="sugg">${esc(r.note)}</div>` : ""}
        <div class="sugg" style="color:var(--muted)">deterministic system calculation (solve_energy_balance) — not an LLM value</div></div>`));
    } else {
      rl.append(el(`<div class="finding warning">
        <div class="title">${esc(r.node)} <span class="mono" style="color:var(--muted)">${esc(r.kind || "")}</span> — unsupported, not solved</div>
        <div class="expl">${esc(r.reason || "")}</div>
        <div class="sugg">affected: <b>${esc((r.reconcilable_properties || []).join(", "))}</b> — nothing was invented</div></div>`));
    }
  }
  out.append(wrap);
}

function renderPlan(out, plan) {
  out.innerHTML = `<div class="note">${esc(plan.final_text || "(model gave no summary)")}</div>
    <h2>Proposed changes (${plan.proposals.length}) — review before applying</h2>`;
  for (const p of plan.proposals) out.append(el(`<div class="proposal">${esc(p.tool)} ${esc(JSON.stringify(p.arguments))}</div>`));

  renderReconciliations(out, plan.reconciliations);

  const prov = plan.provenance || [];
  const flagged = prov.filter(i => i.flagged);
  if (prov.length) {
    const pw = el(`<div style="margin-top:14px"><h2>Parameter sources</h2>
      <p class="sub">Every material value is traced to its source. <b>AI-invented</b> values (no legitimate source) and <b>unverified</b> derivations (a balance that does not close, cannot be evaluated, or rests on fabricated inputs) are removed on apply unless you acknowledge them; verified derivations from authorized inputs are kept.</p>
      <div class="list" id="prov-list"></div></div>`);
    const pl = pw.querySelector("#prov-list");
    for (const i of prov) {
      const canApprove = i.flagged;
      pl.append(el(`<div class="prov-item">
        <div><span class="mono">${esc(i.entity)}.${esc(i.property)}</span> = <b>${esc(i.value)}</b> ${provBadge(i.provenance)}</div>
        <div class="sub">${esc(i.justification)}</div>
        ${canApprove ? `<label class="prov-approve"><input type="checkbox" class="prov-chk" data-entity="${esc(i.entity)}" data-prop="${esc(i.property)}"/> acknowledge &amp; keep (not evidence-backed)</label>` : ""}
      </div>`));
    }
    out.append(pw);
  }

  const pv = plan.preview_validation;
  out.append(el(`<div class="btn-row" style="margin-top:10px">
    <span class="badge ${pv.counts.error?'error':'ok'}">${pv.counts.error} error</span>
    <span class="badge warning">${pv.counts.warning} warning</span>
    <span class="badge info">${pv.counts.info} info</span>
    ${flagged.length?`<span class="badge error">${flagged.length} to remove</span>`:""}
    <span class="chip">preview before the provenance gate</span></div>`));
  if (!plan.proposals.length) { out.append(el(`<div class="note">Nothing to apply.</div>`)); return; }

  const controls = el(`<div class="btn-row" style="margin-top:12px"><button class="btn" id="ai-apply">Approve & apply</button>
    <button class="btn secondary" id="ai-discard">Discard</button></div>`);
  out.append(controls);
  const applyOut = el(`<div id="apply-out" style="margin-top:10px"></div>`); out.append(applyOut);
  controls.querySelector("#ai-discard").onclick = () => { state.plan = null; out.innerHTML = `<div class="note">Discarded. Nothing was written.</div>`; };
  controls.querySelector("#ai-apply").onclick = async () => {
    const approved = Array.from(out.querySelectorAll(".prov-chk:checked")).map(c => [c.dataset.entity, c.dataset.prop]);
    try {
      const r = await api(`/api/projects/${state.projectId}/agent/apply`, { method: "POST",
        body: { proposals: plan.proposals, request: state.planRequest || "", approved,
                base_revision: plan.base_revision } });
      if (r.stale) {
        applyOut.innerHTML = `<div class="finding warning"><div class="title">Project changed since this plan was reviewed</div>
          <div class="expl">${esc(r.message || "Re-run the plan and review against the current project.")}</div></div>`;
        toast("Project changed — re-run the plan");
        state.plan = null; await openProject(state.projectId); return;
      }
      if (r.applied_ok === false) {
        applyOut.innerHTML = `<div class="finding error"><div class="title">Not applied — nothing was persisted</div>
          <div class="expl">${esc(r.message || "One or more approved operations could not be applied.")}</div></div>`;
        toast("Apply failed — nothing persisted");
        state.plan = null; await openProject(state.projectId); return;
      }
      const stripped = r.stripped || [];
      let html = `<div class="finding ${r.counts.error?'error':'info'}"><div class="title">Applied — project now rev ${r.revision}</div>`;
      if (stripped.length) html += `<div class="expl">Provenance gate removed ${stripped.length} non-evidence-backed value(s): ${stripped.map(s=>esc(s.entity+"."+s.property)+" ("+esc(s.value)+")").join(", ")}.</div>`;
      else html += `<div class="expl">No non-evidence-backed values to remove.</div>`;
      html += `<div class="sugg">Completeness: <b>${esc(String(r.completeness||"").toUpperCase())}</b> — ${esc(r.completeness_reason||"")}</div>`;
      html += `<div class="sugg">Final validation: ${r.counts.error} error, ${r.counts.warning} warning, ${r.counts.info} info</div></div>`;
      applyOut.innerHTML = html;
      toast(stripped.length ? `Applied; ${stripped.length} value(s) removed` : `Applied — rev ${r.revision}`);
      state.plan = null; await openProject(state.projectId);
    } catch (e) { toast(e.message); }
  };
}

views.status = async () => {
  await refreshStatus();
  const c = $("#content"); c.innerHTML = ""; const s = state.status || {};
  c.append(el(`<div><h1>Status</h1><p class="sub">Execution mode, AI provider, and offline readiness.</p></div>`));
  c.append(el(`<div class="card"><div class="kv">
    <span class="k">active provider</span><span>${esc(s.active_provider)}</span>
    <span class="k">active model</span><span class="mono">${esc(s.active_model)}</span>
    <span class="k">language model</span><span>${s.is_language_model?"yes":"no (deterministic planner)"}</span>
    <span class="k">strict offline</span><span>${s.strict_offline?"ON (fail-closed)":"off"}</span>
    <span class="k">allow cloud</span><span>${s.allow_cloud?"yes":"no"}</span>
    <span class="k">preflight</span><span>${s.preflight_ok?"ready":"not ready"}</span>
    <span class="k">detail</span><span>${esc(s.provider_detail)}</span></div></div>`));
  const checks = el(`<div class="card"><h2>Preflight checks</h2><div class="list" id="chk"></div></div>`);
  for (const ch of (s.checks || [])) checks.querySelector("#chk").append(el(
    `<div class="finding ${ch.ok?"info":(ch.required?"error":"warning")}"><div class="title">${ch.ok?"✓":"✗"} ${esc(ch.name)} <span class="mono" style="color:var(--muted)">${ch.required?"required":"optional"}</span></div><div class="expl">${esc(ch.detail)}</div></div>`));
  c.append(checks);
};

// ---- documents (cross-document intelligence) -------------------------------
const docState = { id: null, overview: null, plan: null };

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error("cannot read file"));
    r.onload = () => { const s = String(r.result); resolve(s.substring(s.indexOf(",") + 1)); };
    r.readAsDataURL(file);
  });
}

async function openDocProject(pid) {
  docState.id = pid; docState.plan = null;
  docState.overview = await api(`/api/doc-projects/${pid}`);
}

views.documents = async () => {
  const c = $("#content"); c.innerHTML = "";
  c.append(el(`<div><h1>Documents</h1><p class="sub">Import P&amp;ID drawings (DXF) and registers (XLSX); query them, check cross-document consistency, and let the local AI propose coordinated changes for your approval. Files stay on this machine.</p></div>`));

  const create = el(`<div class="card"><h2>New document project</h2>
    <div class="row"><div><label>Name</label><input id="dp-name" placeholder="e.g. Unit 100 package"/></div></div>
    <div class="btn-row"><button class="btn" id="dp-create">Create</button></div></div>`);
  c.append(create);
  create.querySelector("#dp-create").onclick = async () => {
    const name = create.querySelector("#dp-name").value.trim();
    if (!name) return toast("Name required");
    try { const p = await api("/api/doc-projects", { method: "POST", body: { name } });
      await openDocProject(p.id); go("documents"); toast("Created " + p.id); }
    catch (e) { toast(e.message); }
  };

  if (!docState.id) {
    const list = el(`<div class="card"><h2>Document projects</h2><div class="list" id="dp-list"></div></div>`);
    c.append(list);
    const lst = list.querySelector("#dp-list");
    let projects = [];
    try { projects = (await api("/api/doc-projects")).doc_projects; } catch (e) { toast(e.message); }
    if (!projects.length) lst.append(el(`<div class="empty">No document projects yet. Create one above.</div>`));
    for (const p of projects) {
      const row = el(`<div class="list-item"><div><b>${esc(p.name)}</b> <span class="mono" style="color:var(--muted)">${esc(p.id)}</span></div>
        <div class="btn-row"><button class="btn secondary">Open</button></div></div>`);
      row.querySelector("button").onclick = async () => { try { await openDocProject(p.id); go("documents"); } catch (e) { toast(e.message); } };
      lst.append(row);
    }
    return;
  }

  await renderDocDetail(c);
};

async function renderDocDetail(c) {
  const ov = docState.overview;
  const head = el(`<div class="card"><div class="row" style="justify-content:space-between">
    <div><h2 style="margin:0">${esc(ov.name)}</h2><span class="mono" style="color:var(--muted)">${esc(ov.id)}</span></div>
    <div class="btn-row"><button class="btn secondary" id="dp-back">← All projects</button></div></div></div>`);
  c.append(head);
  head.querySelector("#dp-back").onclick = () => { docState.id = null; docState.overview = null; docState.plan = null; go("documents"); };

  // Upload
  const up = el(`<div class="card"><h2>Add document</h2>
    <p class="sub">Supported: DXF drawings, XLSX registers. Macros are never executed; charts/images may not round-trip.</p>
    <div class="btn-row"><input type="file" id="dp-file" accept=".dxf,.xlsx,.xlsm"/><button class="btn" id="dp-upload">Upload</button></div></div>`);
  c.append(up);
  up.querySelector("#dp-upload").onclick = async () => {
    const f = up.querySelector("#dp-file").files[0];
    if (!f) return toast("Choose a file first");
    try {
      const content_base64 = await fileToBase64(f);
      const r = await api(`/api/doc-projects/${docState.id}/documents`, { method: "POST", body: { filename: f.name, content_base64 } });
      toast(`Imported ${r.filename}: ${r.entities} entities`);
      await openDocProject(docState.id); go("documents");
    } catch (e) { toast(e.message); }
  };

  // Documents + counts
  const docsCard = el(`<div class="card"><h2>Documents</h2><div class="list" id="dp-docs"></div>
    <div class="kv" id="dp-counts" style="margin-top:12px"></div></div>`);
  c.append(docsCard);
  const dl = docsCard.querySelector("#dp-docs");
  if (!ov.documents.length) dl.append(el(`<div class="empty">No documents yet — upload a DXF or XLSX above.</div>`));
  for (const d of ov.documents) {
    dl.append(el(`<div class="finding info"><div class="title">${esc(d.filename)} <span class="mono" style="color:var(--muted)">${esc(d.kind)}${d.revision?(" · rev "+esc(d.revision)):""}</span></div>${d.unsupported && d.unsupported.length?`<div class="expl">${esc(d.unsupported.join("; "))}</div>`:""}</div>`));
  }
  const k = docsCard.querySelector("#dp-counts");
  for (const [label, val] of Object.entries(ov.counts))
    k.append(el(`<span class="k">${esc(label)}</span><span>${esc(val)}</span>`));

  // Consistency
  const cons = ov.consistency;
  const cc = el(`<div class="card"><h2>Cross-document consistency</h2>
    <p class="sub">Status: <b>${esc(String(cons.completeness).toUpperCase())}</b> — ${cons.counts.error||0} error, ${cons.counts.warning||0} warning, ${cons.counts.info||0} info</p>
    <div class="list" id="dp-cons"></div></div>`);
  c.append(cc);
  const cl = cc.querySelector("#dp-cons");
  if (!cons.findings.length) cl.append(el(`<div class="empty">No inconsistencies found among the executed checks.</div>`));
  for (const f of cons.findings)
    cl.append(el(`<div class="finding ${f.severity==="error"?"error":(f.severity==="warning"?"warning":"info")}"><div class="title">${esc(f.title)}</div><div class="expl mono">${esc(f.check)}${f.entities&&f.entities.length?(" · "+esc(f.entities.join(", "))):""}</div></div>`));

  // Assistant
  const asst = el(`<div class="card"><h2>AI assistant</h2>
    <p class="sub">Ask the local model to propose a coordinated change. It proposes only — nothing is written until you approve.</p>
    <textarea id="dp-req" rows="2" placeholder="e.g. Add a standby pump P-101B alongside P-101A"></textarea>
    <div class="btn-row"><button class="btn" id="dp-plan">Plan</button></div>
    <div id="dp-proposal"></div></div>`);
  c.append(asst);
  asst.querySelector("#dp-plan").onclick = async () => {
    const request = asst.querySelector("#dp-req").value.trim();
    if (!request) return toast("Enter a request");
    const out = asst.querySelector("#dp-proposal"); out.innerHTML = `<div class="sub">Planning…</div>`;
    try {
      docState.plan = await api(`/api/doc-projects/${docState.id}/agent/plan`, { method: "POST", body: { request } });
      renderDocProposal(out, docState.plan);
    } catch (e) { out.innerHTML = ""; toast(e.message); }
  };
  if (docState.plan) renderDocProposal(asst.querySelector("#dp-proposal"), docState.plan);
}

function renderDocProposal(out, plan) {
  out.innerHTML = "";
  if (plan.provider_error) { out.append(el(`<div class="finding error"><div class="title">Model error</div><div class="expl">${esc(plan.provider_error)}</div></div>`)); return; }
  const cs = plan.change_set;
  if (!cs) {
    out.append(el(`<div class="finding warning"><div class="title">No change proposed</div><div class="expl">${esc(plan.final_text || "The agent did not propose a change set.")}</div></div>`));
    return;
  }
  const ops = (cs.operations || []).map(o => `<li><span class="mono">${esc(o.kind)}</span> → ${esc(o.output_relpath)} <span style="color:var(--muted)">${esc(o.description||"")}</span></li>`).join("");
  const assume = (cs.assumptions || []).map(a => `<li>${esc(a)}</li>`).join("");
  const missing = (plan.missing_inputs || cs.missing_inputs || []).map(m => `<li>${esc(m)}</li>`).join("");
  const card = el(`<div class="finding info" style="margin-top:12px">
    <div class="title">Proposed: ${esc(cs.title)} <span class="mono" style="color:var(--muted)">review required</span></div>
    <div class="expl"><b>Operations</b><ul>${ops}</ul>
      ${assume?`<b>Assumptions</b><ul>${assume}</ul>`:""}
      ${missing?`<b>Missing information (not invented)</b><ul>${missing}</ul>`:""}</div>
    <div class="btn-row"><button class="btn" id="dp-apply">Approve &amp; apply</button></div>
    <div id="dp-apply-out"></div></div>`);
  out.append(card);
  card.querySelector("#dp-apply").onclick = async () => {
    const o = card.querySelector("#dp-apply-out");
    try {
      const r = await api(`/api/doc-projects/${docState.id}/agent/apply`, { method: "POST", body: { change_set: cs, confirm: true } });
      if (!r.applied_ok) {
        o.innerHTML = `<div class="finding error"><div class="title">Not applied${r.stale?" — stale":""}</div><div class="expl">${esc(r.message||"nothing was written")}</div></div>`;
        toast("Apply failed — nothing written"); return;
      }
      o.innerHTML = `<div class="finding info"><div class="title">Applied — ${r.outputs.length} document(s) written</div><div class="expl mono">${esc((r.outputs||[]).join(", "))}</div></div>`;
      toast("Applied — revision files written");
      await openDocProject(docState.id);
    } catch (e) { toast(e.message); }
  };
}

// ---- router ----------------------------------------------------------------
function go(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === view));
  (views[view] || views.projects)().catch(e => toast(e.message));
}

document.querySelectorAll(".nav-item").forEach(b => b.onclick = () => go(b.dataset.view));
$("#theme-toggle").onclick = toggleTheme;

(async function init() {
  await refreshStatus();
  go("projects");
})();
