"""Self-contained HTML/CSS/JS UI for the localhost-only Clue-Print Setup Wizard."""

import json


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Clue-Print Local Setup Wizard</title>
<style>
  :root {
    --bg: #0f172a;
    --surface: #1e293b;
    --raised: #273549;
    --border: #334155;
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-dark: #0369a1;
    --ok: #34d399;
    --warn: #fbbf24;
    --err: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  .wrap { max-width: 960px; margin: 0 auto; padding: 24px 20px 64px; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding-bottom: 16px; border-bottom: 1px solid var(--border); margin-bottom: 20px;
  }
  header h1 { margin: 0; font-size: 1.45rem; }
  .pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
    border-radius: 999px; font-size: 0.8rem; font-weight: 600;
    background: rgba(56, 189, 248, 0.14); color: var(--accent); border: 1px solid rgba(56, 189, 248, 0.35);
  }
  .pill.warn { background: rgba(251, 191, 36, 0.14); color: var(--warn); border-color: rgba(251, 191, 36, 0.4); }
  .pill.ok { background: rgba(52, 211, 153, 0.14); color: var(--ok); border-color: rgba(52, 211, 153, 0.4); }
  .pill.err { background: rgba(248, 113, 113, 0.14); color: var(--err); border-color: rgba(248, 113, 113, 0.4); }
  .panel {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 20px; margin-bottom: 18px;
  }
  .steps-nav {
    display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px;
  }
  .step-crumb {
    padding: 6px 12px; border-radius: 8px; font-size: 0.85rem; font-weight: 600;
    background: var(--surface); border: 1px solid var(--border); color: var(--muted); cursor: pointer;
  }
  .step-crumb.active { background: var(--accent); color: #082f49; border-color: var(--accent); }
  .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
  .choice-card {
    text-align: left; padding: 16px; border-radius: 10px; border: 1px solid var(--border);
    background: var(--raised); color: var(--text); cursor: pointer; font: inherit;
    transition: border-color 0.15s, transform 0.1s;
  }
  .choice-card:hover, .choice-card.selected { border-color: var(--accent); transform: translateY(-1px); }
  .choice-card.selected { box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.35); }
  .choice-card h3 { margin: 0 0 6px; font-size: 1rem; }
  .choice-card p { margin: 0; font-size: 0.85rem; color: var(--muted); }
  .callout {
    padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border);
    background: rgba(15, 23, 42, 0.55); margin: 12px 0; font-size: 0.9rem;
  }
  .callout.ok { border-color: rgba(52, 211, 153, 0.5); background: rgba(52, 211, 153, 0.08); }
  .callout.warn { border-color: rgba(251, 191, 36, 0.5); background: rgba(251, 191, 36, 0.08); }
  .callout.err { border-color: rgba(248, 113, 113, 0.5); background: rgba(248, 113, 113, 0.1); }
  .callout ol, .callout ul { margin: 6px 0 0; padding-left: 20px; }
  .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 14px; }
  label.field { display: flex; flex-direction: column; gap: 6px; font-size: 0.88rem; font-weight: 600; }
  label.field span.hint { font-weight: 400; font-size: 0.78rem; color: var(--muted); }
  input[type="text"], input[type="password"], select, textarea {
    width: 100%; padding: 9px 11px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--bg); color: var(--text); font: inherit;
  }
  textarea { min-height: 130px; font-family: ui-monospace, Consolas, monospace; font-size: 0.85rem; }
  .input-row { display: flex; gap: 8px; }
  .actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; align-items: center; }
  button.btn {
    padding: 9px 15px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--raised); color: var(--text); font: inherit; font-size: 0.9rem; font-weight: 600;
    cursor: pointer;
  }
  button.btn:hover:not(:disabled) { border-color: var(--accent); }
  button.btn:disabled { opacity: 0.55; cursor: not-allowed; }
  button.btn.primary { background: var(--accent); color: #082f49; border-color: var(--accent); }
  button.btn.primary:hover:not(:disabled) { filter: brightness(1.08); }
  button.btn.success { background: var(--ok); color: #064e3b; border-color: var(--ok); }
  button.btn.danger { background: rgba(248, 113, 113, 0.16); color: #fecaca; border-color: rgba(248, 113, 113, 0.45); }
  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  th { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }
  .row-actions { display: flex; flex-wrap: wrap; gap: 6px; }
  .row-actions button { padding: 5px 9px; font-size: 0.8rem; }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Clue-Print Local Setup Wizard</h1>
      <div style="color:var(--muted);font-size:0.86rem;margin-top:2px;">
        Localhost-only (127.0.0.1) &middot; Writes read-only <code>config/printers.json</code> &middot; Secrets stay write-only
      </div>
    </div>
    <div class="actions" style="margin-top:0;">
      <span class="pill" id="fleet-count-pill">Loading...</span>
      <button type="button" class="btn success" id="btn-finish-top">Finish &amp; Apply</button>
    </div>
  </header>

  <nav class="steps-nav" aria-label="Wizard sections">
    <button type="button" class="step-crumb active" data-view="home">1. Start</button>
    <button type="button" class="step-crumb" data-view="model">2. Pick Model</button>
    <button type="button" class="step-crumb" data-view="details">3. Connect &amp; Test</button>
    <button type="button" class="step-crumb" data-view="fleet">Fleet List</button>
    <button type="button" class="step-crumb" data-view="bulk">Bulk Import</button>
    <button type="button" class="step-crumb" data-view="scan">Scan Subnet</button>
  </nav>

  <div id="global-alert" class="callout" hidden></div>

  <!-- VIEW: HOME -->
  <section id="view-home" class="panel">
    <h2 style="margin-top:0;">What would you like to do?</h2>
    <div id="home-status" class="callout"></div>
    <div id="dummy-banner" class="callout warn" hidden>
      <strong>Example printers detected:</strong>
      <span id="dummy-banner-text"></span>
      <div class="actions" style="margin-top:10px;">
        <button type="button" class="btn danger" id="btn-clear-dummies">Remove example printers &amp; start fresh</button>
      </div>
    </div>
    <div class="cards" style="margin-top:14px;">
      <button type="button" class="choice-card" id="goal-add">
        <h3>+ Add a Printer</h3>
        <p>Guided 3-step setup: pick your Bambu model, enter IP &amp; code, and test live read-only MQTT.</p>
      </button>
      <button type="button" class="choice-card" id="goal-fleet">
        <h3>Manage / Fix Printers</h3>
        <p>Update a rotated Access Code, change an IP, test live connectivity, or remove a printer.</p>
      </button>
      <button type="button" class="choice-card" id="goal-bulk">
        <h3>Bulk Import (CSV)</h3>
        <p>Paste multiple printers from a spreadsheet, preview validation, and save in one step.</p>
      </button>
      <button type="button" class="choice-card" id="goal-scan">
        <h3>Scan a LAN Subnet (/24)</h3>
        <p>Find devices listening on TCP 8883 on any private subnet (10.x, 172.16-31.x, 192.168.x).</p>
      </button>
    </div>
  </section>

  <!-- VIEW: STEP 2 MODEL -->
  <section id="view-model" class="panel" hidden>
    <h2 style="margin-top:0;">Step 2: Pick the Printer Model</h2>
    <p style="color:var(--muted);margin-top:0;">Choosing the model first tailors the screen instructions and MQTT behavior for your printer.</p>
    <div class="cards" id="model-cards"></div>
    <div id="model-instructions" class="callout" hidden></div>
    <div class="actions">
      <button type="button" class="btn" id="btn-model-back">&larr; Back</button>
      <button type="button" class="btn primary" id="btn-model-next" disabled>Continue to Connection Details &rarr;</button>
    </div>
  </section>

  <!-- VIEW: STEP 3 DETAILS & TEST -->
  <section id="view-details" class="panel" hidden>
    <h2 style="margin-top:0;" id="details-heading">Step 3: Connection Details &amp; Live Test</h2>
    <div id="details-model-guide" class="callout"></div>
    <form id="printer-form">
      <input type="hidden" id="field-id" value="">
      <div class="form-grid">
        <label class="field">Printer Name
          <input type="text" id="field-name" required maxlength="80" placeholder="e.g. Printoit">
          <span class="hint">Friendly label shown on the dashboard card.</span>
        </label>
        <label class="field">Model
          <input type="text" id="field-model" required maxlength="40" placeholder="P1S, X1E, H2D, H2C, X2D">
          <span class="hint">Canonicalized automatically for known Bambu models.</span>
        </label>
        <label class="field">Private LAN IPv4 Address
          <input type="text" id="field-ip" required maxlength="64" placeholder="e.g. 192.168.6.101 or 10.42.0.101">
          <span class="hint">Any private RFC1918 LAN host (10.x, 172.16-31.x, or 192.168.x).</span>
        </label>
        <label class="field">Location / Group (optional)
          <input type="text" id="field-location" maxlength="40" placeholder="e.g. Print Farm, Rack A">
          <span class="hint">Optional label; defaults to the printer's subnet if blank.</span>
        </label>
        <label class="field">Serial Number
          <input type="text" id="field-serial" maxlength="64" placeholder="Printer serial number" autocomplete="off">
          <span class="hint" id="hint-serial">Required for MQTT topic subscription (no spaces or / + #).</span>
        </label>
        <label class="field">LAN Access Code
          <div class="input-row">
            <input type="password" id="field-code" maxlength="64" placeholder="8-character access code" autocomplete="new-password">
            <button type="button" class="btn" id="btn-toggle-code">Show</button>
          </div>
          <span class="hint" id="hint-code">Stored write-only; never echoed back by the wizard.</span>
        </label>
      </div>
      <div id="test-result" class="callout" hidden></div>
      <div class="actions">
        <button type="button" class="btn" id="btn-details-back">&larr; Back</button>
        <button type="button" class="btn" id="btn-test-conn">Test Live Connection</button>
        <button type="submit" class="btn primary" id="btn-save-printer">Save Printer</button>
      </div>
    </form>
  </section>

  <!-- VIEW: POST-SAVE NEXT STEP -->
  <section id="view-saved" class="panel" hidden>
    <h2 style="margin-top:0;">Printer Saved</h2>
    <div id="saved-summary" class="callout ok"></div>
    <div class="actions">
      <button type="button" class="btn primary" id="btn-add-another">+ Add Another Printer</button>
      <button type="button" class="btn" id="btn-view-fleet">View Fleet List</button>
      <button type="button" class="btn success" id="btn-finish-saved">Finish &amp; Apply Changes</button>
    </div>
  </section>

  <!-- VIEW: FLEET LIST -->
  <section id="view-fleet" class="panel" hidden>
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
      <h2 style="margin:0;">Configured Printers</h2>
      <div class="actions" style="margin:0;">
        <button type="button" class="btn primary" id="btn-fleet-add">+ Add Printer</button>
      </div>
    </div>
    <div id="fleet-issues" class="callout warn" hidden></div>
    <div id="fleet-test-banner" class="callout" hidden></div>
    <div style="overflow-x:auto;margin-top:12px;">
      <table>
        <thead>
          <tr><th>ID</th><th>Name</th><th>Model</th><th>IP</th><th>Serial</th><th>Actions</th></tr>
        </thead>
        <tbody id="fleet-tbody"></tbody>
      </table>
    </div>
  </section>

  <!-- VIEW: BULK IMPORT -->
  <section id="view-bulk" class="panel" hidden>
    <h2 style="margin-top:0;">Bulk Import Printers (CSV / Tab-Separated)</h2>
    <p style="color:var(--muted);margin-top:0;">
      One printer per line: <code>Name, Model, IP, Serial, AccessCode</code> (optional 6th column: <code>Location</code>).
      Header rows are skipped automatically.
    </p>
    <textarea id="bulk-text" placeholder="Name,Model,IP,Serial,AccessCode,Location&#10;Printoit,P1S,192.168.6.101,01P00A000000001,12345678,Rack A"></textarea>
    <div id="bulk-result" class="callout" hidden></div>
    <div class="actions">
      <button type="button" class="btn" id="btn-bulk-back">&larr; Back</button>
      <button type="button" class="btn" id="btn-bulk-preview">Preview &amp; Validate</button>
      <button type="button" class="btn primary" id="btn-bulk-commit">Import Valid Rows</button>
    </div>
  </section>

  <!-- VIEW: SUBNET SCAN -->
  <section id="view-scan" class="panel" hidden>
    <h2 style="margin-top:0;">Scan a Private LAN Subnet (/24)</h2>
    <p style="color:var(--muted);margin-top:0;">
      Checks TCP port 8883 across one exact private /24 subnet (no credentials sent). Click any found IP to configure it.
    </p>
    <div class="input-row" style="max-width:420px;">
      <input type="text" id="scan-subnet" placeholder="e.g. 192.168.6.0/24 or 10.42.0.0/24">
      <button type="button" class="btn primary" id="btn-run-scan">Scan /24</button>
    </div>
    <div id="scan-result" class="callout" hidden></div>
    <div class="actions">
      <button type="button" class="btn" id="btn-scan-back">&larr; Back</button>
    </div>
  </section>

  <!-- VIEW: DONE -->
  <section id="view-done" class="panel" hidden>
    <h2 style="margin-top:0;">Setup Complete</h2>
    <div id="done-summary" class="callout ok"></div>
    <p style="color:var(--muted);">
      The local setup wizard has shut down cleanly. If you launched it via <code>scripts\\run-setup-wizard.ps1</code>,
      the launcher will now lock file permissions and restart the Clue-Print dashboard container.
    </p>
  </section>
</div>

<script>
"use strict";
const CSRF_TOKEN = __CSRF_TOKEN__;
let wizardState = { printers: [], models: [], issues: [], count: 0, dummy_count: 0 };
let selectedModel = "";
let pendingIp = "";

async function api(path, method = "GET", body = null) {
  const opts = { method, headers: { "X-Wizard-Token": CSRF_TOKEN } };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `Request failed (HTTP ${resp.status})`);
  }
  return data;
}

function showAlert(text, kind = "err") {
  const el = document.getElementById("global-alert");
  if (!text) { el.hidden = true; return; }
  el.className = `callout ${kind}`;
  el.textContent = text;
  el.hidden = false;
}

function showView(name) {
  showAlert("");
  for (const sec of document.querySelectorAll("section[id^='view-']")) {
    sec.hidden = sec.id !== `view-${name}`;
  }
  for (const btn of document.querySelectorAll(".step-crumb")) {
    btn.classList.toggle("active", btn.dataset.view === name);
  }
}

function renderState() {
  const pill = document.getElementById("fleet-count-pill");
  const errCount = wizardState.issues.filter(i => i.severity === "error").length;
  pill.textContent = `${wizardState.count} printer${wizardState.count === 1 ? "" : "s"}` +
    (errCount ? ` · ${errCount} issue${errCount === 1 ? "" : "s"}` : " · valid");
  pill.className = "pill " + (errCount ? "warn" : (wizardState.count ? "ok" : ""));

  const homeStatus = document.getElementById("home-status");
  if (!wizardState.count) {
    homeStatus.className = "callout";
    homeStatus.textContent = "No printers are configured yet. Pick 'Add a Printer', 'Bulk Import', or 'Scan a LAN Subnet' below to begin.";
  } else if (errCount) {
    homeStatus.className = "callout warn";
    homeStatus.textContent = `${wizardState.count} printers configured, with ${errCount} configuration issue(s) to resolve before production launch.`;
  } else {
    homeStatus.className = "callout ok";
    homeStatus.textContent = `${wizardState.count} printers configured and offline validation passed.`;
  }

  const dummyBanner = document.getElementById("dummy-banner");
  if (wizardState.dummy_count > 0) {
    document.getElementById("dummy-banner-text").textContent =
      ` ${wizardState.dummy_count} sample/dummy printer(s) (192.0.2.x / DUMMY credentials) are in your private config.`;
    dummyBanner.hidden = false;
  } else {
    dummyBanner.hidden = true;
  }

  renderModelCards();
  renderFleetTable();
}

function renderModelCards() {
  const wrap = document.getElementById("model-cards");
  wrap.replaceChildren();
  for (const m of wizardState.models) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "choice-card" + (selectedModel === m.code ? " selected" : "");
    const h3 = document.createElement("h3");
    h3.textContent = m.title;
    const p = document.createElement("p");
    p.textContent = m.protocol;
    btn.append(h3, p);
    btn.addEventListener("click", () => selectModel(m.code));
    wrap.append(btn);
  }
}

function modelGuideFor(code) {
  const upper = (code || "").toUpperCase();
  return wizardState.models.find(m => m.code === upper) || wizardState.models[wizardState.models.length - 1];
}

function renderGuideBox(container, code) {
  const guide = modelGuideFor(code);
  if (!guide) { container.hidden = true; return; }
  container.hidden = false;
  container.replaceChildren();
  const strong = document.createElement("strong");
  strong.textContent = `${guide.title} — where to find credentials on the printer:`;
  const ol = document.createElement("ol");
  for (const step of guide.screen_steps) {
    const li = document.createElement("li");
    li.textContent = step;
    ol.append(li);
  }
  container.append(strong, ol);
}

function selectModel(code) {
  selectedModel = code;
  renderModelCards();
  renderGuideBox(document.getElementById("model-instructions"), code);
  document.getElementById("btn-model-next").disabled = false;
}

function openDetailsForm(printer = null) {
  const editing = Boolean(printer);
  document.getElementById("details-heading").textContent = editing
    ? `Edit Printer #${printer.id}: ${printer.name}`
    : "Step 3: Connection Details & Live Test";
  document.getElementById("field-id").value = editing ? String(printer.id) : "";
  document.getElementById("field-name").value = editing ? printer.name : "";
  const modelVal = editing ? printer.model : (selectedModel === "OTHER" ? "" : selectedModel);
  document.getElementById("field-model").value = modelVal;
  document.getElementById("field-ip").value = editing ? printer.ip : pendingIp;
  document.getElementById("field-location").value = editing ? (printer.location || "") : "";
  document.getElementById("field-serial").value = "";
  document.getElementById("field-code").value = "";
  document.getElementById("hint-serial").textContent = editing && printer.serial_hint
    ? `Saved: ${printer.serial_hint} — leave blank to keep existing serial.`
    : "Required for MQTT topic subscription (no spaces or / + #).";
  document.getElementById("hint-code").textContent = editing && printer.has_access_code
    ? "Saved (write-only) — leave blank to keep existing access code, or type a new one to rotate it."
    : "Stored write-only; never echoed back by the wizard.";
  document.getElementById("test-result").hidden = true;
  renderGuideBox(document.getElementById("details-model-guide"), modelVal || selectedModel || "OTHER");
  pendingIp = "";
  showView("details");
}

function renderFleetTable() {
  const tbody = document.getElementById("fleet-tbody");
  tbody.replaceChildren();
  const issuesBox = document.getElementById("fleet-issues");
  if (wizardState.issues.length) {
    issuesBox.hidden = false;
    issuesBox.replaceChildren();
    const h = document.createElement("strong");
    h.textContent = "Configuration checks:";
    const ul = document.createElement("ul");
    for (const iss of wizardState.issues) {
      const li = document.createElement("li");
      li.textContent = `Record ${iss.record} (${iss.severity}): ${iss.message}`;
      ul.append(li);
    }
    issuesBox.append(h, ul);
  } else {
    issuesBox.hidden = true;
  }

  if (!wizardState.printers.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.style.color = "var(--muted)";
    td.textContent = "No printers configured yet.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const p of wizardState.printers) {
    const tr = document.createElement("tr");
    const cols = [
      String(p.id),
      p.name + (p.is_dummy ? " (example)" : ""),
      p.model,
      p.ip + (p.location ? ` · ${p.location}` : ""),
      p.serial_hint || "missing",
    ];
    for (const text of cols) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.append(td);
    }
    const tdAct = document.createElement("td");
    const act = document.createElement("div");
    act.className = "row-actions";

    const testBtn = document.createElement("button");
    testBtn.type = "button";
    testBtn.className = "btn";
    testBtn.textContent = "Test";
    testBtn.addEventListener("click", () => quickTestPrinter(p, testBtn));

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn";
    editBtn.textContent = "Edit / Code";
    editBtn.addEventListener("click", () => openDetailsForm(p));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn danger";
    delBtn.textContent = "Remove";
    delBtn.addEventListener("click", async () => {
      if (!window.confirm(`Remove printer #${p.id} (${p.name}) from config/printers.json?`)) return;
      try {
        const res = await api(`/api/wizard/printers/${p.id}`, "DELETE");
        wizardState = res.state;
        renderState();
      } catch (err) { showAlert(err.message); }
    });

    act.append(testBtn, editBtn, delBtn);
    tdAct.append(act);
    tr.append(tdAct);
    tbody.append(tr);
  }
}

async function quickTestPrinter(printer, button) {
  const banner = document.getElementById("fleet-test-banner");
  button.disabled = true;
  button.textContent = "Testing...";
  banner.className = "callout";
  banner.textContent = `Testing live read-only MQTT connection to ${printer.name} (${printer.ip})...`;
  banner.hidden = false;
  try {
    const res = await api("/api/wizard/test", "POST", { printer_id: printer.id });
    banner.className = "callout " + (res.ok ? (res.code === "connected_reporting" ? "ok" : "warn") : "err");
    banner.textContent = `${printer.name}: ${res.label} — ${res.detail}`;
  } catch (err) {
    banner.className = "callout err";
    banner.textContent = `${printer.name}: ${err.message}`;
  } finally {
    button.disabled = false;
    button.textContent = "Test";
  }
}

async function loadState() {
  try {
    wizardState = await api("/api/wizard/state");
    renderState();
  } catch (err) {
    showAlert(err.message);
  }
}

document.querySelectorAll(".step-crumb").forEach(btn => {
  btn.addEventListener("click", () => {
    if (btn.dataset.view === "details" && !document.getElementById("field-model").value && !selectedModel) {
      showView("model");
      return;
    }
    showView(btn.dataset.view);
  });
});

document.getElementById("goal-add").addEventListener("click", () => { pendingIp = ""; selectedModel = ""; showView("model"); renderModelCards(); document.getElementById("model-instructions").hidden = true; document.getElementById("btn-model-next").disabled = true; });
document.getElementById("goal-fleet").addEventListener("click", () => showView("fleet"));
document.getElementById("goal-bulk").addEventListener("click", () => showView("bulk"));
document.getElementById("goal-scan").addEventListener("click", () => showView("scan"));
document.getElementById("btn-fleet-add").addEventListener("click", () => document.getElementById("goal-add").click());
document.getElementById("btn-model-back").addEventListener("click", () => showView("home"));
document.getElementById("btn-model-next").addEventListener("click", () => openDetailsForm(null));
document.getElementById("btn-details-back").addEventListener("click", () => {
  showView(document.getElementById("field-id").value ? "fleet" : "model");
});
document.getElementById("btn-bulk-back").addEventListener("click", () => showView("home"));
document.getElementById("btn-scan-back").addEventListener("click", () => showView("home"));
document.getElementById("btn-add-another").addEventListener("click", () => document.getElementById("goal-add").click());
document.getElementById("btn-view-fleet").addEventListener("click", () => showView("fleet"));

document.getElementById("btn-toggle-code").addEventListener("click", () => {
  const input = document.getElementById("field-code");
  const btn = document.getElementById("btn-toggle-code");
  const showing = input.type === "text";
  input.type = showing ? "password" : "text";
  btn.textContent = showing ? "Show" : "Hide";
});

document.getElementById("btn-clear-dummies").addEventListener("click", async () => {
  if (!window.confirm("Remove all example/dummy printers from config/printers.json?")) return;
  try {
    const res = await api("/api/wizard/clear-dummies", "POST", {});
    wizardState = res.state;
    renderState();
    showAlert(`Removed ${res.removed} example printer(s).`, "ok");
  } catch (err) { showAlert(err.message); }
});

document.getElementById("btn-test-conn").addEventListener("click", async () => {
  const box = document.getElementById("test-result");
  const btn = document.getElementById("btn-test-conn");
  const editingId = document.getElementById("field-id").value;
  const payload = {
    ip: document.getElementById("field-ip").value.trim(),
    model: document.getElementById("field-model").value.trim(),
    serial: document.getElementById("field-serial").value.trim(),
    access_code: document.getElementById("field-code").value,
  };
  if (editingId) payload.printer_id = Number(editingId);
  btn.disabled = true;
  btn.textContent = "Testing...";
  box.className = "callout";
  box.textContent = "Running bounded 5-second read-only TLS + MQTT handshake...";
  box.hidden = false;
  try {
    const res = await api("/api/wizard/test", "POST", payload);
    box.className = "callout " + (res.ok ? (res.code === "connected_reporting" ? "ok" : "warn") : "err");
    box.textContent = `${res.label}: ${res.detail}`;
  } catch (err) {
    box.className = "callout err";
    box.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "Test Live Connection";
  }
});

document.getElementById("printer-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showAlert("");
  const editingId = document.getElementById("field-id").value;
  const payload = {
    name: document.getElementById("field-name").value,
    model: document.getElementById("field-model").value,
    ip: document.getElementById("field-ip").value,
    location: document.getElementById("field-location").value,
    serial: document.getElementById("field-serial").value,
    access_code: document.getElementById("field-code").value,
  };
  try {
    const res = editingId
      ? await api(`/api/wizard/printers/${editingId}`, "PUT", payload)
      : await api("/api/wizard/printers", "POST", payload);
    wizardState = res.state;
    renderState();
    document.getElementById("saved-summary").textContent =
      `Saved #${res.printer.id} ${res.printer.name} (${res.printer.model} @ ${res.printer.ip}) to config/printers.json.`;
    showView("saved");
  } catch (err) {
    showAlert(err.message);
  }
});

async function runBulk(dryRun) {
  const box = document.getElementById("bulk-result");
  try {
    const res = await api("/api/wizard/bulk-import", "POST", {
      text: document.getElementById("bulk-text").value,
      dry_run: dryRun,
    });
    wizardState = res.state;
    renderState();
    box.hidden = false;
    box.replaceChildren();
    if (res.errors.length) {
      box.className = "callout err";
      const strong = document.createElement("strong");
      strong.textContent = `${res.valid_count} valid, ${res.errors.length} error(s) — fix errors before importing:`;
      const ul = document.createElement("ul");
      for (const e of res.errors) {
        const li = document.createElement("li");
        li.textContent = `Row ${e.row}: ${e.error}`;
        ul.append(li);
      }
      box.append(strong, ul);
    } else if (res.imported) {
      box.className = "callout ok";
      box.textContent = `Imported ${res.valid_count} printer(s) cleanly into config/printers.json.`;
      document.getElementById("bulk-text").value = "";
    } else {
      box.className = "callout ok";
      box.textContent = `Preview passed: ${res.valid_count} printer(s) ready to import.`;
    }
  } catch (err) {
    box.hidden = false;
    box.className = "callout err";
    box.textContent = err.message;
  }
}
document.getElementById("btn-bulk-preview").addEventListener("click", () => runBulk(true));
document.getElementById("btn-bulk-commit").addEventListener("click", () => runBulk(false));

document.getElementById("btn-run-scan").addEventListener("click", async () => {
  const subnet = document.getElementById("scan-subnet").value.trim();
  const box = document.getElementById("scan-result");
  const btn = document.getElementById("btn-run-scan");
  btn.disabled = true;
  btn.textContent = "Scanning...";
  box.hidden = false;
  box.className = "callout";
  box.textContent = `Scanning ${subnet} for open TCP 8883 hosts (typically 15-30 seconds)...`;
  try {
    const res = await api("/api/wizard/discover", "POST", { subnet });
    box.replaceChildren();
    if (!res.candidates.length) {
      box.className = "callout warn";
      box.textContent = `Scanned ${res.scanned} hosts in ${res.subnet}; no TCP 8883 candidates responded.`;
    } else {
      box.className = "callout ok";
      const strong = document.createElement("strong");
      strong.textContent = `Found ${res.candidates.length} TCP 8883 candidate(s) in ${res.subnet}:`;
      const div = document.createElement("div");
      div.className = "actions";
      div.style.marginTop = "10px";
      for (const c of res.candidates) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "btn" + (c.already_configured ? "" : " primary");
        b.textContent = c.ip + (c.already_configured ? " (already added)" : " -> Add");
        b.disabled = c.already_configured;
        b.addEventListener("click", () => {
          pendingIp = c.ip;
          selectedModel = "";
          showView("model");
          renderModelCards();
          document.getElementById("model-instructions").hidden = true;
          document.getElementById("btn-model-next").disabled = true;
        });
        div.append(b);
      }
      box.append(strong, div);
    }
  } catch (err) {
    box.className = "callout err";
    box.textContent = err.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "Scan /24";
  }
});

async function finishWizard() {
  try {
    const res = await api("/api/wizard/finish", "POST", {});
    const errs = res.state.issues.filter(i => i.severity === "error").length;
    const summary = document.getElementById("done-summary");
    summary.className = "callout " + (errs ? "warn" : "ok");
    summary.textContent = `Saved ${res.state.count} printer(s) to config/printers.json` +
      (errs ? ` (${errs} warning/error issue(s) remain — check before launching).` : " — all validation checks passed.");
    showView("done");
  } catch (err) {
    showAlert(err.message);
  }
}
document.getElementById("btn-finish-top").addEventListener("click", finishWizard);
document.getElementById("btn-finish-saved").addEventListener("click", finishWizard);

loadState();
</script>
</body>
</html>
"""


def render_wizard_html(csrf_token):
    return _HTML_TEMPLATE.replace("__CSRF_TOKEN__", json.dumps(str(csrf_token)))
