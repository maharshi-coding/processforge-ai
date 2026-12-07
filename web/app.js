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

  // Propose a change (deterministic quick action + local AI)
  const asst = el(`<div class="card"><h2>Propose a change</h2>
    <p class="sub">Propose a coordinated change for review. Nothing is written until you approve. The proposal is held on the server and applied by id — the operations never round-trip through the browser.</p>
    <div class="row">
      <div><label>Duty pump tag</label><input id="dp-src" placeholder="P-101A"/></div>
      <div><label>New standby tag</label><input id="dp-new" placeholder="P-101B"/></div>
    </div>
    <div class="btn-row"><button class="btn" id="dp-standby">Propose standby pump</button></div>
    <div class="row" style="margin-top:14px">
      <div><label>Rename equipment — current tag</label><input id="dp-ren-old" placeholder="P-101A"/></div>
      <div><label>New tag</label><input id="dp-ren-new" placeholder="P-201A"/></div>
    </div>
    <div class="btn-row"><button class="btn secondary" id="dp-rename">Propose rename across documents</button></div>
    <label style="margin-top:14px;display:block">Or ask the local AI</label>
    <textarea id="dp-req" rows="2" placeholder="e.g. Add a standby pump P-101B alongside P-101A"></textarea>
    <div class="btn-row"><button class="btn secondary" id="dp-plan">Plan with AI</button></div>
    <div id="dp-proposal"></div></div>`);
  c.append(asst);
  const out = asst.querySelector("#dp-proposal");
  asst.querySelector("#dp-standby").onclick = async () => {
    const source_pump_tag = asst.querySelector("#dp-src").value.trim() || "P-101A";
    const new_tag = asst.querySelector("#dp-new").value.trim() || "P-101B";
    out.innerHTML = `<div class="sub">Preparing proposal…</div>`;
    try {
      const prop = await api(`/api/doc-projects/${docState.id}/proposals`, { method: "POST", body: { source_pump_tag, new_tag } });
      await showProposal(out, prop.proposal_id, prop);
    } catch (e) { out.innerHTML = ""; toast(e.message); }
  };
  asst.querySelector("#dp-rename").onclick = async () => {
    const old_tag = asst.querySelector("#dp-ren-old").value.trim();
    const new_tag = asst.querySelector("#dp-ren-new").value.trim();
    if (!old_tag || !new_tag) return toast("Enter the current and new tag");
    out.innerHTML = `<div class="sub">Finding every document that references ${esc(old_tag)}…</div>`;
    try {
      const prop = await api(`/api/doc-projects/${docState.id}/rename`, { method: "POST", body: { old_tag, new_tag } });
      await showProposal(out, prop.proposal_id, prop);
    } catch (e) { out.innerHTML = ""; toast(e.message); }
  };
  asst.querySelector("#dp-plan").onclick = async () => {
    const request = asst.querySelector("#dp-req").value.trim();
    if (!request) return toast("Enter a request");
    out.innerHTML = `<div class="sub">Planning with the local model…</div>`;
    try {
      const plan = await api(`/api/doc-projects/${docState.id}/agent/plan`, { method: "POST", body: { request } });
      if (!plan.proposal_id) {
        out.innerHTML = `<div class="finding warning"><div class="title">No change proposed</div><div class="expl">${esc(plan.final_text || plan.provider_error || "The agent did not propose a change.")}</div></div>`;
        return;
      }
      await showProposal(out, plan.proposal_id, plan);
    } catch (e) { out.innerHTML = ""; toast(e.message); }
  };
}

async function showProposal(out, proposalId, summary) {
  out.innerHTML = `<div class="sub">Loading preview…</div>`;
  let pv, reqs;
  try { pv = await api(`/api/doc-projects/${docState.id}/proposals/${proposalId}/preview`); }
  catch (e) { out.innerHTML = ""; return toast("preview: " + e.message); }
  try { reqs = (summary && summary.requirements) || await api(`/api/doc-projects/${docState.id}/proposals/${proposalId}/requirements`); }
  catch (_) { reqs = { fields: [] }; }
  renderProposalReview(out, proposalId, summary, pv, reqs);
}

function renderProposalReview(out, proposalId, summary, pv, reqs) {
  out.innerHTML = "";
  const assume = (pv.assumptions || summary.assumptions || []).map(a => `<li>${esc(a)}</li>`).join("");
  const missingList = (pv.missing_inputs || summary.missing_inputs || []);
  const missing = missingList.map(m => `<li>${esc(m)}</li>`).join("");
  const outputs = (pv.outputs || summary.outputs || []).map(o => `<code>${esc(o)}</code>`).join(" ");
  const supersedes = summary.superseded_proposal_id || summary.supersedes;
  out.append(el(`<div class="finding info" style="margin-top:12px">
    <div class="title">Proposed: ${esc(pv.title || (summary.change_set && summary.change_set.title) || "change")} <span class="mono" style="color:var(--muted)">review required · ${esc(proposalId)}</span></div>
    <div class="expl">
      ${supersedes?`<div class="sub">Recomputed from supplied inputs — supersedes <span class="mono">${esc(supersedes)}</span>, which is no longer applicable.</div>`:""}
      ${assume?`<b>Assumptions</b><ul>${assume}</ul>`:""}
      ${missing?`<b>Missing information (not invented)</b><ul>${missing}</ul>`:"<div class=\"sub\">No outstanding missing information.</div>"}
      <b>Files that will be written</b><div>${outputs || "<i>none</i>"}</div>
    </div></div>`));

  renderProvenance(out, summary.provided_inputs || (summary.change_set && summary.change_set.provided_inputs));
  renderGeneratedRecords(out, summary.generated_records || (summary.change_set && summary.change_set.generated_records));
  renderAffectedDocs(out, summary);
  if ((reqs.fields || []).length)
    renderGuidedForm(out, proposalId, reqs, missingList);

  for (const d of (pv.drawings || [])) out.append(renderDrawingPreview(d));
  for (const r of (pv.registers || [])) out.append(renderRegisterPreview(r));
  for (const cp of (pv.connections || [])) out.append(renderConnectionProposal(cp));

  const applyCard = el(`<div class="card"><div class="btn-row"><button class="btn" id="dp-apply">Approve &amp; apply</button></div><div id="dp-apply-out"></div></div>`);
  out.append(applyCard);
  applyCard.querySelector("#dp-apply").onclick = async () => {
    const o = applyCard.querySelector("#dp-apply-out");
    try {
      const r = await api(`/api/doc-projects/${docState.id}/proposals/${proposalId}/apply`, { method: "POST", body: { confirm: true } });
      if (!r.applied_ok) {
        o.innerHTML = `<div class="finding error"><div class="title">Not applied${r.stale?" — stale (source changed)":""}</div><div class="expl">${esc(r.message||"nothing was written")}</div></div>`;
        toast("Apply failed — nothing written"); return;
      }
      o.innerHTML = `<div class="finding info"><div class="title">Applied — ${r.outputs.length} document(s) written</div><div class="expl mono">${esc((r.outputs||[]).join(", "))}</div></div>`;
      toast("Applied — revision files written");
      await openDocProject(docState.id);
    } catch (e) { toast(e.message); }
  };
}

function renderProvenance(out, provided) {
  if (!provided || !provided.length) return;
  const card = el(`<div class="card"><h2>Engineer-supplied inputs</h2><div class="list" id="dp-prov"></div></div>`);
  const list = card.querySelector("#dp-prov");
  for (const p of provided) {
    const prov = p.status === "approved_assumption" ? "approved assumption" : "user-provided";
    const cls = p.status === "approved_assumption" ? "warning" : "info";
    const u = p.unit ? (" " + p.unit) : "";
    list.append(el(`<div class="finding ${cls}"><div class="title">${esc(p.label || p.name)}: ${esc(p.value)}${esc(u)} <span class="mono" style="color:var(--muted)">${esc(prov)}${p.unsupported ? " · not calculated by platform" : ""}</span></div></div>`));
  }
  out.append(card);
}

function provBadge(status) {
  const label = { user_provided: "user-provided", approved_assumption: "approved assumption",
    proposed_copy: "copied — review", derived: "derived", unknown: "unknown" }[status] || status;
  const cls = status === "unknown" ? "muted" : "";
  return `<span class="mono" style="color:var(--${cls || "text"},inherit)">${esc(label)}</span>`;
}

function renderGeneratedRecords(out, records) {
  if (!records || !records.length) return;
  const card = el(`<div class="card"><h2>New register rows — field provenance</h2>
    <p class="sub">Every value written into a new row, with its source. Copied and inherited values are flagged for review; unsupplied technical attributes are left unknown, never invented or treated as verified.</p></div>`);
  for (const rec of records) {
    const rows = (rec.fields || []).map(f => {
      const val = (f.value === "" || f.value == null) ? "<i>unknown</i>" : esc(f.value);
      return `<tr><td class="mono">${esc(f.header)}</td><td>${val}</td><td>${provBadge(f.status)}</td><td class="mono" style="color:var(--muted)">${esc(f.source || "")}</td></tr>`;
    }).join("");
    card.append(el(`<div class="finding ${rec.record === "motor" ? "info" : "warning"}"><div class="title">${esc(rec.record)} row: ${esc(rec.tag)} <span class="mono" style="color:var(--muted)">${esc(rec.sheet || "")} · ${esc(rec.document || "")}</span></div><table class="diff"><tr><th>Field</th><th>Value</th><th>Provenance</th><th>Source</th></tr>${rows}</table></div>`));
  }
  out.append(card);
}

function renderAffectedDocs(out, summary) {
  const ents = summary.affected_entities || (summary.change_set && summary.change_set.affected_entities) || [];
  const subject = ents[0];
  const card = el(`<div class="card"><h2>Affected documents</h2><div class="list" id="dp-dep"></div></div>`);
  out.append(card);
  const list = card.querySelector("#dp-dep");
  const docs = summary.affected_documents || (summary.change_set && summary.change_set.affected_documents) || [];
  if (docs.length)
    list.append(el(`<div class="finding info"><div class="title">Documents in this change set</div><div class="expl mono">${esc(docs.join(", "))}</div></div>`));
  if (!subject) return;
  list.append(el(`<div class="sub" id="dp-dep-load">Discovering documents that depend on ${esc(subject)}…</div>`));
  api(`/api/doc-projects/${docState.id}/dependents?tag=${encodeURIComponent(subject)}`).then(dep => {
    const load = list.querySelector("#dp-dep-load"); if (load) load.remove();
    const files = dep.affected_document_files || [];
    if (!files.length) list.append(el(`<div class="empty">No other documents depend on ${esc(subject)}.</div>`));
    for (const fobj of files) {
      const recs = (dep.records || []).filter(r => r.document_id === fobj.document_id);
      const detail = recs.map(r => `${esc(r.dependency)}${r.column_header ? (" · " + esc(r.column_header)) : ""} @ ${esc(r.location)}${r.editable ? "" : " (manual)"}`).join("; ");
      const cls = recs.some(r => !r.editable) ? "warning" : "info";
      list.append(el(`<div class="finding ${cls}"><div class="title">${esc(fobj.filename)} <span class="mono" style="color:var(--muted)">${esc(fobj.kind)}</span></div><div class="expl mono">${detail}</div></div>`));
    }
    for (const c of (dep.conflicts || []))
      list.append(el(`<div class="finding error"><div class="title">Conflict — review required</div><div class="expl">${esc(c.reason)}</div></div>`));
    for (const n of (dep.notes || []))
      list.append(el(`<div class="finding warning"><div class="title">Note</div><div class="expl">${esc(n)}</div></div>`));
  }).catch(() => { const load = list.querySelector("#dp-dep-load"); if (load) load.textContent = "Could not load dependents."; });
}

function renderGuidedForm(out, proposalId, reqs, missingList) {
  const needed = (missingList || []).length;
  const card = el(`<div class="card"><h2>Provide missing engineering information</h2>
    <p class="sub">Supply what you can for <b>${esc(reqs.subject || "this change")}</b>.${needed ? "" : " Everything needed has been provided; you can still add or revise values."} Nothing is mandatory and nothing is invented — values you leave blank stay reported as missing. Tick “approved assumption” for a value you are approving as an engineering assumption rather than a confirmed fact, then recompute the proposal (this mints a new proposal and retires the current one).</p>
    <div id="gi-fields"></div>
    <div id="gi-errs"></div>
    <div class="btn-row"><button class="btn" id="gi-recompute">Recompute proposal</button></div></div>`);
  const f = card.querySelector("#gi-fields");
  for (const fld of reqs.fields) {
    const req = fld.requirement === "required" ? " · required" : " · optional";
    const unit = fld.unit ? ` (${esc(fld.unit)})` : "";
    const unsup = fld.unsupported ? ` · <span class="mono" style="color:var(--warn,#c90)">not calculated by platform</span>` : "";
    const control = fld.field_type === "bool"
      ? `<select class="gi-val"><option value="">—</option><option value="true">Yes / required</option><option value="false">No / not required</option></select>`
      : `<input class="gi-val" placeholder="${esc(fld.help || "")}"/>`;
    const unitInput = fld.dimension ? `<input class="gi-unit" style="max-width:90px" value="${esc(fld.unit)}" title="unit"/>` : ``;
    const inheritable = ["motor_power", "motor_speed", "motor_voltage"].includes(fld.name);
    const inheritCb = inheritable
      ? `<label style="font-weight:normal;margin-top:4px;display:block"><input type="checkbox" class="gi-inherit-cb"/> inherit duty motor's value as an approved assumption (if left blank)</label>`
      : "";
    f.append(el(`<div class="gi-row" data-name="${esc(fld.name)}" style="margin:0 0 12px">
      <label>${esc(fld.label)}${unit}<span class="mono" style="color:var(--muted)">${req}${unsup}</span></label>
      <div class="row">${control}${unitInput}</div>
      <label style="font-weight:normal;margin-top:4px"><input type="checkbox" class="gi-assume-cb"/> approved assumption</label>
      ${inheritCb}
    </div>`));
  }
  card.querySelector("#gi-recompute").onclick = async () => {
    const inputs = {}, units = {}, approved = [], inherit = [];
    card.querySelectorAll(".gi-row").forEach(row => {
      const name = row.dataset.name;
      const v = (row.querySelector(".gi-val").value || "").trim();
      const inh = row.querySelector(".gi-inherit-cb");
      if (!v) { if (inh && inh.checked) inherit.push(name); return; }
      inputs[name] = v;
      const u = row.querySelector(".gi-unit"); if (u && u.value.trim()) units[name] = u.value.trim();
      if (row.querySelector(".gi-assume-cb").checked) approved.push(name);
    });
    const errs = card.querySelector("#gi-errs");
    if (!Object.keys(inputs).length && !inherit.length) { errs.innerHTML = `<div class="finding warning"><div class="title">Nothing entered</div><div class="expl">Enter at least one value, or tick a value to inherit, to recompute.</div></div>`; return; }
    errs.innerHTML = `<div class="sub">Validating and recomputing…</div>`;
    try {
      const rc = await api(`/api/doc-projects/${docState.id}/proposals/${proposalId}/recompute`, { method: "POST", body: { inputs, units, approved_assumptions: approved, inherit } });
      if (!rc.ok) {
        const g = rc.guided || {};
        errs.innerHTML = `<div class="finding error"><div class="title">Validation failed — proposal unchanged</div><div class="expl"><ul>${(g.errors || ["invalid input"]).map(e => `<li>${esc(e)}</li>`).join("")}</ul></div></div>`;
        return;
      }
      toast("Recomputed — new proposal for review");
      await showProposal(out, rc.proposal_id, rc);
    } catch (e) { errs.innerHTML = ""; toast(e.message); }
  };
  out.append(card);
}

function renderDrawingPreview(d) {
  const card = el(`<div class="card"><h2>Drawing: ${esc(d.source_relpath)}</h2>
    <div class="btn-row">
      <button class="btn secondary" data-v="original">Original</button>
      <button class="btn secondary" data-v="proposed">Proposed</button>
      <button class="btn secondary" data-v="changes">Changes</button>
      <button class="btn secondary" id="dp-fit">Fit</button>
    </div>
    <div class="svg-stage" id="svg-stage"></div>
    <div class="list" id="dp-added" style="margin-top:10px"></div></div>`);
  const stage = card.querySelector("#svg-stage");
  const svgs = { original: d.original_svg, proposed: d.proposed_svg, changes: d.changes_svg };
  let viewer = { fit() {} };
  const show = (v) => { viewer = mountSvg(stage, svgs[v] || ""); };
  card.querySelectorAll("button[data-v]").forEach(b => (b.onclick = () => show(b.dataset.v)));
  card.querySelector("#dp-fit").onclick = () => viewer.fit();
  const added = card.querySelector("#dp-added");
  for (const a of (d.added || []))
    added.append(el(`<div class="finding info"><div class="title">+ ${esc(a.new_tag||"(entity)")} <span class="mono" style="color:var(--muted)">${esc(a.block||"")} · handle ${esc(a.new_handle||"")}</span></div><div class="expl">${esc(a.detail||"")}</div></div>`));
  for (const a of (d.modified || []))
    added.append(el(`<div class="finding warning"><div class="title">~ ${esc(a.new_tag||a.detail||"(entity)")} <span class="mono" style="color:var(--muted)">modified · handle ${esc(a.new_handle||"")}</span></div><div class="expl">${esc(a.detail||"")}</div></div>`));
  for (const a of (d.removed || []))
    added.append(el(`<div class="finding error"><div class="title">− ${esc(a.new_tag||a.detail||"(entity)")} <span class="mono" style="color:var(--muted)">removed · handle ${esc(a.new_handle||"")}</span></div><div class="expl">${esc(a.detail||"")}</div></div>`));
  if (d.warnings && d.warnings.length)
    added.append(el(`<div class="finding warning"><div class="title">Rendering notes</div><div class="expl">${esc(d.warnings.join(" · "))}</div></div>`));
  show("changes");
  return card;
}

function renderRegisterPreview(r) {
  const card = el(`<div class="card"><h2>Register: ${esc(r.source_relpath)}</h2></div>`);
  for (const row of (r.added_rows || [])) {
    const cells = Object.entries(row.cells || {}).map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
    card.append(el(`<div class="finding info"><div class="title">+ Added row in ${esc(row.sheet)} (row ${esc(row.row)})</div><table class="diff">${cells}</table></div>`));
  }
  for (const m of (r.modified_cells || []))
    card.append(el(`<div class="finding warning"><div class="title">~ ${esc(m.sheet)}!${esc(m.cell)} <span class="mono" style="color:var(--muted)">${esc(m.header)}</span></div><div class="expl">${esc(m.original)} → ${esc(m.proposed)}</div></div>`));
  for (const dc of (r.deleted_cells || []))
    card.append(el(`<div class="finding error"><div class="title">− ${esc(dc.sheet)}!${esc(dc.cell)}</div><div class="expl">removed: ${esc(dc.original)}</div></div>`));
  if (!(r.added_rows||[]).length && !(r.modified_cells||[]).length && !(r.deleted_cells||[]).length)
    card.append(el(`<div class="empty">No cell changes.</div>`));
  return card;
}

function renderConnectionProposal(cp) {
  const card = el(`<div class="card"><h2>Connections: ${esc(cp.standby_pump)} ↔ ${esc(cp.duty_pump)}</h2>
    <p class="sub">${cp.complete ? "" : "Incomplete — requires engineering review. "}${esc(cp.reason || "")}</p></div>`);
  for (const c of (cp.proposed_connections || []))
    card.append(el(`<div class="finding warning"><div class="title">⚑ ${esc(c.role)} — ${esc(c.line_tag || c.line_handle)} <span class="mono" style="color:var(--muted)">${esc(c.status)}</span></div><div class="expl">${esc(c.note || "")}${c.to_equipment ? (" → " + esc(c.to_equipment)) : ""}</div></div>`));
  if (!(cp.proposed_connections || []).length)
    card.append(el(`<div class="empty">No connections proposed (insufficient connectivity).</div>`));
  if (cp.missing_inputs && cp.missing_inputs.length)
    card.append(el(`<div class="finding error"><div class="title">Missing design information (not invented)</div><div class="expl"><ul>${cp.missing_inputs.map(m => `<li>${esc(m)}</li>`).join("")}</ul></div></div>`));
  return card;
}

// Lightweight SVG pan/zoom/fit by adjusting the viewBox (no dependencies).
function mountSvg(container, svgString) {
  container.innerHTML = svgString;
  const svg = container.querySelector("svg");
  if (!svg) { container.innerHTML = `<div class="empty">no drawing</div>`; return { fit() {} }; }
  svg.setAttribute("width", "100%"); svg.setAttribute("height", "100%");
  svg.style.display = "block"; svg.style.cursor = "grab";
  let vb = svg.viewBox && svg.viewBox.baseVal && svg.viewBox.baseVal.width ? svg.viewBox.baseVal : null;
  if (!vb) {
    const w = parseFloat(svg.getAttribute("width")) || 1000, h = parseFloat(svg.getAttribute("height")) || 1000;
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`); vb = svg.viewBox.baseVal;
  }
  const orig = { x: vb.x, y: vb.y, w: vb.width, h: vb.height };
  const set = (x, y, w, h) => svg.setAttribute("viewBox", `${x} ${y} ${w} ${h}`);
  container.onwheel = (e) => {
    e.preventDefault();
    const b = svg.viewBox.baseVal, f = e.deltaY < 0 ? 0.85 : 1.18;
    const mx = b.x + b.width * (e.offsetX / container.clientWidth);
    const my = b.y + b.height * (e.offsetY / container.clientHeight);
    set(mx - (mx - b.x) * f, my - (my - b.y) * f, b.width * f, b.height * f);
  };
  let drag = null;
  container.onpointerdown = (e) => {
    const b = svg.viewBox.baseVal;
    drag = { x: e.clientX, y: e.clientY, bx: b.x, by: b.y, bw: b.width, bh: b.height };
    svg.style.cursor = "grabbing"; try { container.setPointerCapture(e.pointerId); } catch (_) {}
  };
  container.onpointermove = (e) => {
    if (!drag) return;
    const dx = (e.clientX - drag.x) / container.clientWidth * drag.bw;
    const dy = (e.clientY - drag.y) / container.clientHeight * drag.bh;
    set(drag.bx - dx, drag.by - dy, drag.bw, drag.bh);
  };
  const end = () => { drag = null; svg.style.cursor = "grab"; };
  container.onpointerup = end; container.onpointerleave = end;
  return { fit() { set(orig.x, orig.y, orig.w, orig.h); } };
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
