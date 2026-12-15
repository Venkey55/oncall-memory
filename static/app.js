const AGENTS = {
  triage: { label: "Triage", role: "Impact & severity", icon: "T", thinking: "Assessing severity, signals and blast radius…" },
  historian: { label: "Historian", role: "Hindsight memory", icon: "H", thinking: "Searching Hindsight memory banks for similar incidents…" },
  remediation: { label: "Remediation", role: "Fix plan", icon: "R", thinking: "Drafting a fix plan grounded in recalled memories…" },
  scribe: { label: "Scribe", role: "Postmortem → memory", icon: "S", thinking: "Writing the postmortem and retaining it in Hindsight…" },
};

const $ = (sel) => document.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

let serverState = null;
let activeIncidentId = null;
let approvalIncidentId = null;
let currentWritten = [];
let pendingThinking = {};
let busy = false;

function feedEl() { return $("#feed"); }
function scrollFeed() { const f = feedEl(); f.scrollTop = f.scrollHeight; }

function renderText(text) {
  let html = esc(text || "");
  html = html.replace(/^#{1,6}\s*/gm, "");
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  return html;
}

function shortBank(bank) { return bank === "team" ? "team" : String(bank || "").replace(/^svc-/, ""); }
function bankClass(bank) { return bank === "team" ? "team" : ""; }

function fmtTime(ts) {
  try { return new Date(ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  catch { return ""; }
}

function incidentIdOfMemory(m) {
  if (!m) return "";
  if (m.metadata && m.metadata.incident_id) return m.metadata.incident_id;
  const byText = String(m.text || "").match(/INC-\d{4}/);
  if (byText) return byText[0];
  const byDoc = String(m.document_id || "").match(/INC-\d{4}/);
  return byDoc ? byDoc[0] : "";
}

/* ----------------------------- state ----------------------------- */

const PIPELINE_ORDER = ["triage", "historian", "remediation", "scribe"];

function updateKpis() {
  const alerts = (serverState && serverState.alerts) || [];
  const ledger = (serverState && serverState.ledger) || [];
  const counts = (serverState && serverState.bank_counts) || {};
  const queued = alerts.filter((a) => (a.status || "queued") === "queued").length;
  const awaiting = alerts.filter((a) => a.status === "awaiting_approval").length;
  const resolved = alerts.filter((a) => a.status === "resolved").length;
  const activeBanks = Object.values(counts).filter((n) => Number(n) > 0).length;
  const set = (sel, val) => { const el = $(sel); if (el) el.textContent = val; };
  set("#kpi-queued", queued);
  set("#kpi-queued-sub", `of ${alerts.length} alerts`);
  set("#kpi-awaiting", awaiting);
  set("#kpi-awaiting-sub", awaiting ? "needs human review" : "none pending");
  set("#kpi-resolved", resolved);
  set("#kpi-resolved-sub", resolved ? "postmortems retained" : "none yet");
  set("#kpi-memories", ledger.length);
  set("#kpi-memories-sub", ledger.length ? `across ${activeBanks} bank${activeBanks === 1 ? "" : "s"}` : "memory empty");
  const pct = (n, d) => Math.max(0, Math.min(100, d ? Math.round((n / d) * 100) : 0));
  const setBar = (sel, value) => { const el = $(sel); if (el) el.style.width = `${value}%`; };
  const bankTotal = Math.max(1, Object.keys(counts).length);
  setBar("#bar-queued", pct(queued, alerts.length));
  setBar("#bar-awaiting", awaiting ? 100 : 0);
  setBar("#bar-resolved", pct(resolved, alerts.length));
  setBar("#bar-memories", pct(activeBanks, bankTotal));
}

function resetPipeline() {
  document.querySelectorAll("#pipeline .pipe-step").forEach((el) => el.classList.remove("active", "done"));
}

function setPipelineStep(agent, state) {
  const idx = PIPELINE_ORDER.indexOf(agent);
  if (idx < 0) return;
  document.querySelectorAll("#pipeline .pipe-step").forEach((el) => {
    const stepIdx = PIPELINE_ORDER.indexOf(el.dataset.step);
    if (state === "active") {
      el.classList.toggle("active", stepIdx === idx);
      el.classList.toggle("done", stepIdx < idx);
    } else {
      el.classList.remove("active");
      el.classList.toggle("done", stepIdx <= idx);
    }
  });
}

function completePipeline() {
  document.querySelectorAll("#pipeline .pipe-step").forEach((el) => {
    el.classList.remove("active");
    el.classList.add("done");
  });
}

async function fetchState() {
  const resp = await fetch("/api/state");
  if (!resp.ok) throw new Error(`state request failed (${resp.status})`);
  serverState = await resp.json();
  return serverState;
}

function renderBadges() {
  const cfg = (serverState && serverState.config) || {};
  const memBadge = $("#memory-badge");
  if (cfg.memory_mode === "hindsight") {
    memBadge.textContent = "Memory · Hindsight Cloud";
    memBadge.className = "badge good";
    memBadge.title = `Hindsight at ${cfg.hindsight_base_url || "cloud"}`;
  } else {
    memBadge.textContent = "Memory · Local fallback";
    memBadge.className = "badge warn";
    memBadge.title = "Set HINDSIGHT_API_KEY in .env to use Hindsight Cloud";
  }
  const llmBadge = $("#llm-badge");
  if (cfg.llm_mode === "groq") {
    llmBadge.textContent = `LLM · Groq · ${cfg.model}`;
    llmBadge.className = "badge good";
    llmBadge.title = "Groq chat completions with tool calling";
  } else {
    llmBadge.textContent = "LLM · Heuristic fallback";
    llmBadge.className = "badge warn";
    llmBadge.title = "Set GROQ_API_KEY in .env for LLM agents (free tier at groq.com)";
  }
  $("#memory-mode").textContent = cfg.memory_mode === "hindsight" ? "Hindsight Cloud" : "local fallback";
}

function renderAlerts() {
  const list = $("#alert-list");
  if (!serverState) return;
  list.innerHTML = (serverState.alerts || []).map((a) => {
    const status = a.status || "queued";
    const active = activeIncidentId && a.incident_id === activeIncidentId;
    let statusHtml = "";
    let btnHtml = "";
    if (status === "queued") {
      statusHtml = '<span class="alert-status">Queued</span>';
      btnHtml = `<button class="btn small" data-action="investigate" data-alert="${esc(a.id)}" ${busy ? "disabled" : ""}>Investigate →</button>`;
    } else if (status === "investigating") {
      statusHtml = '<span class="alert-status working">Investigating…</span>';
    } else if (status === "awaiting_approval") {
      statusHtml = '<span class="alert-status awaiting">Awaiting approval</span>';
      btnHtml = `<button class="btn small" data-action="view" data-incident="${esc(a.incident_id)}" ${busy ? "disabled" : ""}>Open →</button>`;
    } else if (status === "resolving") {
      statusHtml = '<span class="alert-status working">Resolving…</span>';
    } else if (status === "resolved") {
      statusHtml = `<span class="alert-status resolved">✓ Resolved · ${esc(a.incident_id || "")}</span>`;
      btnHtml = `<button class="btn small" data-action="view" data-incident="${esc(a.incident_id)}">View</button>`;
    }
    return `<div class="alert-card ${active ? "active" : ""} ${esc(status)}" data-alert-id="${esc(a.id)}">
      <div class="alert-top"><span class="stage-chip">${esc(a.demo_stage || a.id)}</span><span class="sev-chip">${esc(a.severity)}</span></div>
      <div class="alert-title">${esc(a.title)}</div>
      <div class="alert-meta">${esc(a.id)} · ${esc(a.service)}</div>
      <div class="alert-hint">${esc(a.demo_hint || a.summary)}</div>
      <div class="alert-foot">${statusHtml}${btnHtml}</div>
    </div>`;
  }).join("");
  const countEl = $("#alert-count");
  if (countEl) countEl.textContent = `${(serverState.alerts || []).length} alerts`;
  updateKpis();
}

function renderBankStats() {
  const counts = (serverState && serverState.bank_counts) || {};
  const banks = Object.keys(counts).sort((a, b) => (a === "team" ? -1 : b === "team" ? 1 : a.localeCompare(b)));
  if (!banks.includes("team")) banks.unshift("team");
  $("#bank-stats").innerHTML = banks.map((b) =>
    `<div class="bank-row"><span>${esc(shortBank(b))}</span><span class="bank-count">${counts[b] || 0}</span></div>`
  ).join("");
  const total = ((serverState && serverState.ledger) || []).length;
  $("#memory-count").textContent = total ? `${total} memor${total === 1 ? "y" : "ies"}` : "empty";
  updateKpis();
}

function memoryCardHtml(mem, opts = {}) {
  const { compact = false, written = false, score = null } = opts;
  const inc = mem.incident_id || incidentIdOfMemory(mem) || "";
  const text = mem.text || "";
  const flat = text.replace(/\s+/g, " ").trim();
  const snippet = flat.slice(0, 150) + (flat.length > 150 ? "…" : "");
  const bankHtml = written
    ? `<span class="bank-chip written">→ ${esc(shortBank(mem.bank))}</span>`
    : `<span class="bank-chip ${bankClass(mem.bank)}">${esc(shortBank(mem.bank))}</span>`;
  const scoreHtml = score !== null && score !== undefined ? `<span class="mem-score">score ${esc(score)}</span>` : "";
  return `<details class="mem-card ${compact ? "compact" : ""}">
    <summary>
      <div class="mem-top">${bankHtml}${inc ? `<span class="inc-id">${esc(inc)}</span>` : ""}${scoreHtml}</div>
      <p class="mem-snippet">${esc(snippet)}</p>
    </summary>
    <pre class="mem-full">${esc(text)}</pre>
  </details>`;
}

function renderLedger() {
  const ledger = (serverState && serverState.ledger) || [];
  const el = $("#ledger-list");
  if (!ledger.length) {
    el.innerHTML = '<p class="empty">No memories stored yet. Resolve an incident or preload the history backlog.</p>';
    return;
  }
  el.innerHTML = ledger.slice().reverse().slice(0, 12).map((e) =>
    memoryCardHtml({ text: e.text, bank: e.bank, incident_id: e.incident_id, document_id: e.document_id }, { compact: true })
  ).join("");
}

/* ------------------------- memory inspector ----------------------- */

function setRecalled(memories, citations, queries) {
  const el = $("#recalled-list");
  const mems = memories || [];
  if (!mems.length) {
    el.innerHTML = '<p class="empty">No matching memories — cold start. The Historian had no precedent to cite.</p>';
  } else {
    el.innerHTML = mems.map((m) => memoryCardHtml(m, { score: m.score })).join("");
  }
  if (queries && queries.length) {
    el.insertAdjacentHTML(
      "beforeend",
      '<div class="mem-queries">' +
        queries.map((q) => esc(`${q.bank}: ${q.hits} hit${q.hits === 1 ? "" : "s"} — "${String(q.query || "").slice(0, 90)}"`)).join("<br>") +
      "</div>"
    );
  }
}

function renderWritten() {
  const el = $("#written-list");
  if (!currentWritten.length) {
    el.innerHTML = '<p class="empty">Nothing written yet.</p>';
    return;
  }
  el.innerHTML = currentWritten.map((e) =>
    memoryCardHtml({ text: e.text, bank: e.bank, incident_id: e.incident_id, document_id: e.document_id }, { compact: true, written: true })
  ).join("");
}

function addWritten(entry) {
  currentWritten.unshift(entry);
  renderWritten();
}

/* ------------------------------ feed ------------------------------ */

function emptyStateHtml() {
  return `<div class="empty-state">
    <div class="empty-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12h4l2.5-7 5 14 2.5-7H22" /></svg>
    </div>
    <div class="empty-kicker">INCIDENT WORKSPACE</div>
    <h3>Start with ALERT-001</h3>
    <p>Four agents handle one realistic incident. With an empty memory bank the response is generic — every resolved incident writes a lesson into Hindsight so the next alert is faster and smarter.</p>
    <div class="empty-steps">
      <div class="empty-step"><span class="avatar triage">T</span><div><b>Triage</b><span>Classifies impact, severity and blast radius</span></div></div>
      <div class="empty-step"><span class="avatar historian">H</span><div><b>Historian</b><span>Recalls past incidents, fixes and dead ends from Hindsight</span></div></div>
      <div class="empty-step"><span class="avatar remediation">R</span><div><b>Remediation</b><span>Proposes a fix plan and waits for human approval</span></div></div>
      <div class="empty-step"><span class="avatar scribe">S</span><div><b>Scribe</b><span>Writes the postmortem back into memory for the next on-call</span></div></div>
    </div>
    <button class="btn primary empty-cta" data-empty-start="ALERT-001">Investigate ALERT-001 →</button>
  </div>`;
}

function resetFeed(showEmpty) {
  pendingThinking = {};
  resetPipeline();
  feedEl().innerHTML = showEmpty ? emptyStateHtml() : "";
}

function addFeedNote(text, isError = false) {
  const div = document.createElement("div");
  div.className = "feed-note" + (isError ? " error" : "");
  div.textContent = text;
  feedEl().appendChild(div);
  scrollFeed();
}

function setStatus(status) {
  const chip = $("#incident-status");
  chip.textContent = String(status || "idle").replace(/_/g, " ");
  chip.className = "status-chip " + (status || "idle");
}

function setHeaderPending(alertId) {
  $("#incident-title").textContent = `Investigating ${alertId}`;
  $("#incident-subtitle").textContent = "Agents are working…";
  setStatus("investigating");
}

function setHeaderIncident(incident) {
  $("#incident-title").textContent = `${incident.id} · ${incident.service}`;
  $("#incident-subtitle").textContent = incident.title;
}

function showThinking(agent) {
  removeThinking(agent);
  const meta = AGENTS[agent];
  if (!meta) return;
  const div = document.createElement("div");
  div.className = `msg thinking agent-${agent}`;
  div.dataset.thinkingAgent = agent;
  div.innerHTML = `<div class="msg-top">
      <span class="avatar ${agent}">${meta.icon}</span>
      <div><div class="msg-name">${meta.label}<span class="dots"><span>.</span><span>.</span><span>.</span></span></div>
      <div class="msg-role">${meta.role}</div></div>
    </div>
    <div class="thinking-line">${esc(meta.thinking)}</div>`;
  feedEl().appendChild(div);
  pendingThinking[agent] = div;
  scrollFeed();
}

function removeThinking(agent) {
  const node = pendingThinking[agent] || feedEl().querySelector(`[data-thinking-agent="${agent}"]`);
  if (node) node.remove();
  delete pendingThinking[agent];
}

function clearThinking() {
  Object.keys(pendingThinking).forEach(removeThinking);
}

function addMessageCard(agent, content, data = {}, ts = "") {
  removeThinking(agent);
  const meta = AGENTS[agent] || { label: agent, role: "", icon: "?" };
  const card = document.createElement("div");
  card.className = `msg agent-${agent}`;
  const conf = data && data.confidence ? `<span class="conf-pill ${esc(data.confidence)}">${esc(data.confidence)} confidence</span>` : "";
  let footer = "";
  const cites = (data && data.citations) || [];
  if (cites.length) {
    footer += '<span class="cite-label">Cited</span>' + cites.map((c) =>
      `<span class="cite-chip">${esc(c.incident_id)}${c.title ? ` · ${esc(String(c.title).slice(0, 46))}` : ""}</span>`
    ).join("");
  }
  if (agent === "historian" && data && Array.isArray(data.memories)) {
    const modeLabel = data.mode === "llm" ? "tool-calling LLM" : "heuristic recall";
    footer += `<span class="mem-tag">Hindsight recall · ${data.memories.length} memories · ${modeLabel}</span>`;
  }
  card.innerHTML = `<div class="msg-top">
      <span class="avatar ${agent}">${meta.icon}</span>
      <div><div class="msg-name">${esc(meta.label)} ${conf}</div><div class="msg-role">${esc(meta.role)}</div></div>
      <span class="msg-time">${esc(ts ? fmtTime(ts) : "")}</span>
    </div>
    <div class="msg-content">${renderText(content)}</div>
    ${footer ? `<div class="msg-footer">${footer}</div>` : ""}`;
  feedEl().appendChild(card);
  scrollFeed();
  return card;
}

function showApproval(incidentId, suggested) {
  approvalIncidentId = incidentId;
  $("#approval").classList.remove("hidden");
  $("#resolution-note").value = suggested || "";
  $("#resolve-btn").disabled = busy;
  scrollFeed();
}

function hideApproval() {
  approvalIncidentId = null;
  $("#approval").classList.add("hidden");
}

/* --------------------------- streaming ---------------------------- */

function handleStreamEvent(evt) {
  switch (evt.type) {
    case "incident_created": {
      activeIncidentId = evt.incident.id;
      currentWritten = [];
      renderWritten();
      resetFeed(false);
      setHeaderIncident(evt.incident);
      setStatus("investigating");
      addFeedNote(`Incident ${evt.incident.id} opened for ${evt.incident.service} · ${evt.incident.severity}`);
      renderAlerts();
      break;
    }
    case "agent_start":
      showThinking(evt.agent);
      setPipelineStep(evt.agent, "active");
      break;
    case "agent_message": {
      addMessageCard(evt.agent, evt.content, evt.data || {}, evt.ts);
      setPipelineStep(evt.agent, "done");
      if (evt.agent === "historian") {
        const d = evt.data || {};
        setRecalled(d.memories || [], d.citations || [], d.queries || []);
      }
      break;
    }
    case "memory_recall":
      setRecalled(evt.memories || [], evt.citations || [], evt.queries || []);
      break;
    case "memory_write":
      addWritten(evt.memory);
      break;
    case "approval_required":
      removeThinking("remediation");
      setStatus("awaiting_approval");
      showApproval(evt.incident_id, evt.suggested_resolution);
      break;
    case "incident_resolved":
      clearThinking();
      hideApproval();
      setStatus("resolved");
      completePipeline();
      addFeedNote(`Incident ${evt.incident.id} resolved — learned facts written to Hindsight.`);
      break;
    case "error":
      clearThinking();
      resetPipeline();
      addFeedNote(evt.message || "Unknown error", true);
      break;
    default:
      break;
  }
}

async function runStream(url, options, onEvent) {
  try {
    const init = { method: options.method || "POST" };
    if (options.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(options.body);
    }
    const resp = await fetch(url, init);
    if (!resp.ok || !resp.body) {
      addFeedNote(`Request failed (${resp.status})`, true);
      return;
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 1);
        if (!line) continue;
        let evt;
        try { evt = JSON.parse(line); } catch { continue; }
        onEvent(evt);
      }
    }
  } catch (err) {
    addFeedNote(`Connection error: ${err.message}`, true);
  }
}

/* --------------------------- actions ------------------------------ */

async function startInvestigate(alertId) {
  if (busy) return;
  busy = true;
  activeIncidentId = null;
  hideApproval();
  currentWritten = [];
  renderWritten();
  setRecalled([], [], []);
  renderAlerts();
  resetFeed(false);
  feedEl().innerHTML = `<div class="feed-note">Dispatching agents for ${esc(alertId)}…</div>`;
  setHeaderPending(alertId);
  await runStream(`/api/alerts/${encodeURIComponent(alertId)}/investigate`, { method: "POST" }, handleStreamEvent);
  busy = false;
  await syncAfterStream();
}

async function resolveCurrent() {
  if (busy || !approvalIncidentId) return;
  const id = approvalIncidentId;
  const note = $("#resolution-note").value.trim();
  busy = true;
  $("#resolve-btn").disabled = true;
  hideApproval();
  setStatus("resolving");
  await runStream(`/api/incidents/${encodeURIComponent(id)}/resolve`, { method: "POST", body: { resolution_note: note } }, handleStreamEvent);
  busy = false;
  await syncAfterStream();
}

async function syncAfterStream() {
  try {
    await fetchState();
    renderBadges();
    renderAlerts();
    renderBankStats();
    renderLedger();
    if (!activeIncidentId) return;
    const inc = (serverState.incidents || []).find((i) => i.id === activeIncidentId);
    if (!inc) return;
    setHeaderIncident(inc);
    setStatus(inc.status);
    const alert = (serverState.alerts || []).find((a) => a.id === inc.alert_id);
    if (inc.status === "awaiting_approval") {
      if (approvalIncidentId !== inc.id) showApproval(inc.id, (alert && alert.suggested_resolution) || "");
      $("#resolve-btn").disabled = false;
    } else {
      hideApproval();
    }
  } catch (err) {
    /* non-fatal: the stream already rendered the result */
  }
}

function renderIncidentFromState(incident) {
  activeIncidentId = incident.id;
  currentWritten = [];
  hideApproval();
  resetFeed(false);
  setHeaderIncident(incident);
  setStatus(incident.status);
  addFeedNote(`Incident ${incident.id} opened for ${incident.service} · ${incident.severity}`);
  (incident.messages || []).forEach((m) => {
    addMessageCard(m.agent, m.content, m.data || {}, m.ts);
    setPipelineStep(m.agent, "done");
    if (m.agent === "historian") {
      const d = m.data || {};
      setRecalled(d.memories || [], d.citations || [], d.queries || []);
    }
  });
  if (incident.status === "resolved") completePipeline();
  currentWritten = (incident.memory_written || []).slice().reverse();
  renderWritten();
  if (incident.status === "awaiting_approval") {
    const alert = (serverState.alerts || []).find((a) => a.id === incident.alert_id);
    showApproval(incident.id, (alert && alert.suggested_resolution) || "");
  }
  renderAlerts();
  scrollFeed();
}

function showIdle() {
  activeIncidentId = null;
  hideApproval();
  resetFeed(true);
  currentWritten = [];
  renderWritten();
  setRecalled([], [], []);
  $("#incident-title").textContent = "War room";
  $("#incident-subtitle").textContent = "No active incident";
  setStatus("idle");
  renderAlerts();
}

async function resetDemo() {
  if (busy) return;
  busy = true;
  try {
    const resp = await fetch("/api/demo/reset", { method: "POST" });
    if (resp.ok) serverState = await resp.json();
  } catch (err) {
    /* ignore */
  }
  busy = false;
  renderBadges();
  renderBankStats();
  renderLedger();
  showIdle();
}

async function preloadHistory() {
  if (busy) return;
  busy = true;
  const btn = $("#seed-btn");
  btn.disabled = true;
  try {
    const resp = await fetch("/api/memory/seed", { method: "POST" });
    if (resp.ok) {
      const data = await resp.json();
      const seeded = data.seeded || 0;
      delete data.seeded;
      serverState = data;
      renderBadges();
      renderBankStats();
      renderLedger();
      renderAlerts();
      btn.textContent = seeded ? `Preloaded ${seeded} memories ✓` : "History already loaded ✓";
      setTimeout(() => { btn.textContent = "Preload 8 historical incidents"; }, 2200);
    }
  } catch (err) {
    /* ignore */
  }
  busy = false;
  btn.disabled = false;
}

function initNav() {
  const targets = { overview: ".kpi-row", workspace: ".warroom", memory: ".memory-panel" };
  const buttons = document.querySelectorAll(".nav-item[data-nav]");
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      buttons.forEach((b) => b.classList.toggle("active", b === btn));
      const target = $(targets[btn.dataset.nav] || "");
      if (!target) return;
      if (window.matchMedia("(max-width: 1120px)").matches) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      target.classList.remove("spotlight");
      void target.offsetWidth;
      target.classList.add("spotlight");
      setTimeout(() => target.classList.remove("spotlight"), 1600);
    });
  });
}

/* ------------------------------ init ------------------------------ */

async function init() {
  $("#reset-btn").addEventListener("click", resetDemo);
  $("#seed-btn").addEventListener("click", preloadHistory);
  $("#resolve-btn").addEventListener("click", resolveCurrent);
  initNav();
  feedEl().addEventListener("click", (evt) => {
    const btn = evt.target.closest("[data-empty-start]");
    if (!btn || busy) return;
    startInvestigate(btn.dataset.emptyStart);
  });
  $("#alert-list").addEventListener("click", (evt) => {
    const btn = evt.target.closest("button[data-action]");
    if (!btn || busy) return;
    if (btn.dataset.action === "investigate") {
      startInvestigate(btn.dataset.alert);
    } else if (btn.dataset.action === "view") {
      const inc = ((serverState && serverState.incidents) || []).find((i) => i.id === btn.dataset.incident);
      if (inc) renderIncidentFromState(inc);
    }
  });

  try {
    await fetchState();
  } catch (err) {
    feedEl().innerHTML = `<div class="feed-note error">Failed to load state: ${esc(err.message)}</div>`;
    return;
  }
  renderBadges();
  renderBankStats();
  renderLedger();
  const incidents = serverState.incidents || [];
  if (incidents.length) {
    renderIncidentFromState(incidents[incidents.length - 1]);
  } else {
    showIdle();
  }
}

document.addEventListener("DOMContentLoaded", init);
