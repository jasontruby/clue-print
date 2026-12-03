"use strict";

const STATUS_URL = "/api/status/printers";
const HISTORY_RUNS_URL = "/api/status/history/runs";
const HISTORY_EVENTS_URL = "/api/status/history/events";
const REFRESH_INTERVAL_MS = 5000;
const HISTORY_PAGE_SIZE = 50;
const LAYOUTS = ["auto", "1x1", "2x1", "2x2", "3x1", "4x1"];
let historyPage = 1;
let historyTotalPages = 1;

function makeDetail(label, value) {
    const row = document.createElement("div");
    row.className = "printer-detail";
    const name = document.createElement("span");
    name.className = "printer-detail-label";
    name.textContent = label;
    const content = document.createElement("span");
    content.className = "printer-detail-value";
    content.textContent = value;
    row.append(name, content);
    return row;
}

function formatTemperature(value) {
    const temperature = Number(value);
    return Number.isFinite(temperature) ? `${Math.round(temperature)}°C` : "—";
}

function createPrinterCard(printer) {
    const card = document.createElement("article");
    card.className = "camera-card printer-card";
    card.dataset.printerCard = "";

    const header = document.createElement("div");
    header.className = "camera-header";
    const title = document.createElement("h2");
    title.textContent = printer.name || "Printer";
    const status = document.createElement("span");
    status.className = `stream-status ${printer.online ? "connected" : "error"}`;
    status.textContent = printer.online ? "●" : "●";
    status.setAttribute("aria-label", printer.online ? "Online" : "Offline");
    header.append(title, status);

    const details = document.createElement("div");
    details.className = "printer-status";
    const state = document.createElement("div");
    state.className = `status-state ${printer.state || "offline"}`;
    state.textContent = (printer.state || "offline").replaceAll("_", " ");
    details.append(state);

    if (printer.job_name) {
        details.append(makeDetail("Job", printer.job_name));
    }

    if (printer.state === "printing" || printer.state === "paused") {
        const progress = document.createElement("div");
        progress.className = "printer-progress";
        const bar = document.createElement("progress");
        bar.max = 100;
        bar.value = Math.max(0, Math.min(100, Number(printer.progress_pct) || 0));
        bar.setAttribute("aria-label", "Print progress");
        const percentage = document.createElement("span");
        percentage.textContent = `${Math.round(bar.value)}%`;
        progress.append(bar, percentage);
        details.append(progress);
        details.append(makeDetail(
            "Remaining",
            `${Math.max(0, Number(printer.remaining_mins) || 0)} min`
        ));
    }

    const temperatures = document.createElement("div");
    temperatures.className = "printer-temperatures";
    temperatures.append(
        makeDetail("Nozzle", formatTemperature(printer.nozzle_temp)),
        makeDetail("Bed", formatTemperature(printer.bed_temp))
    );
    details.append(temperatures);

    const materials = Array.isArray(printer.ams_slots) ? printer.ams_slots : [];
    if (materials.length) {
        const slots = document.createElement("div");
        slots.className = "ams-slots";
        for (const material of materials) {
            const slot = document.createElement("span");
            slot.className = "ams-slot";
            slot.textContent = material.type || material.name || "Empty";
            if (/^[0-9A-F]{6}$/i.test(material.color || "")) {
                slot.style.borderLeftColor = `#${material.color}`;
            }
            slots.append(slot);
        }
        details.append(slots);
    }

    card.append(header, details);
    return card;
}

function updateSummary(printers) {
    const online = printers.filter((printer) => printer.online).length;
    const indicator = document.getElementById("status-indicator");
    const text = document.getElementById("status-text");
    indicator.classList.toggle("connected", online > 0);
    indicator.classList.toggle("error", online === 0);
    text.textContent = `${online} of ${printers.length} printers online`;
}

function updateHistoryPrinterOptions(printers) {
    const select = document.getElementById("history-printer");
    const selected = select.value;
    const options = [new Option("All printers", "")];
    for (const printer of printers) {
        options.push(new Option(`${printer.name} (${printer.model})`, String(printer.id)));
    }
    select.replaceChildren(...options);
    if (options.some((option) => option.value === selected)) {
        select.value = selected;
    }
}

function formatHistoryTime(value) {
    if (!value) {
        return "—";
    }
    const date = new Date(value);
    return Number.isNaN(date.getTime())
        ? "—"
        : date.toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC");
}

function makeHistoryCell(value) {
    const cell = document.createElement("td");
    cell.textContent = value === null || value === undefined || value === ""
        ? "—"
        : String(value);
    return cell;
}

function renderHistoryRows(elementId, rows, columns) {
    const body = document.getElementById(elementId);
    const rendered = rows.map((row) => {
        const tr = document.createElement("tr");
        for (const column of columns) {
            tr.append(makeHistoryCell(column(row)));
        }
        return tr;
    });
    body.replaceChildren(...rendered);
}

function historyQueryParams(page) {
    const params = new URLSearchParams({
        page: String(page),
        page_size: String(HISTORY_PAGE_SIZE),
    });
    const filters = [
        ["printer_id", document.getElementById("history-printer").value],
        ["outcome", document.getElementById("history-outcome").value],
        ["state", document.getElementById("history-state").value],
        ["from", document.getElementById("history-from").value],
        ["to", document.getElementById("history-to").value],
        ["q", document.getElementById("history-query").value.trim()],
    ];
    for (const [key, value] of filters) {
        if (value) {
            params.set(key, value);
        }
    }
    return params;
}

async function loadHistory() {
    const message = document.getElementById("history-message");
    message.textContent = "Loading history...";
    const params = historyQueryParams(historyPage);
    const eventParams = new URLSearchParams(params);
    eventParams.set("page", "1");
    eventParams.set("page_size", "20");
    try {
        const [runsResponse, eventsResponse] = await Promise.all([
            fetch(`${HISTORY_RUNS_URL}?${params}`, { cache: "no-store" }),
            fetch(`${HISTORY_EVENTS_URL}?${eventParams}`, { cache: "no-store" }),
        ]);
        if (!runsResponse.ok || !eventsResponse.ok) {
            throw new Error("History is currently unavailable");
        }
        const runs = await runsResponse.json();
        const events = await eventsResponse.json();
        if (!Array.isArray(runs.items) || !Array.isArray(events.items)) {
            throw new Error("History response was invalid");
        }
        renderHistoryRows("history-runs", runs.items, [
            (row) => formatHistoryTime(row.started_at),
            (row) => row.printer_name,
            (row) => row.model,
            (row) => row.job_name,
            (row) => row.outcome.replaceAll("_", " "),
            (row) => `${Math.round(Number(row.last_progress_pct) || 0)}%`,
        ]);
        renderHistoryRows("history-events", events.items, [
            (row) => formatHistoryTime(row.occurred_at),
            (row) => row.printer_name,
            (row) => row.event_type.replaceAll("_", " "),
            (row) => row.state,
            (row) => row.job_name,
            (row) => `${Math.round(Number(row.progress_pct) || 0)}%`,
        ]);
        historyTotalPages = Math.max(1, Math.ceil(runs.total / HISTORY_PAGE_SIZE));
        document.getElementById("history-page").textContent =
            `Page ${runs.page} of ${historyTotalPages} (${runs.total} print runs)`;
        document.getElementById("history-previous").disabled = runs.page <= 1;
        document.getElementById("history-next").disabled =
            runs.page >= historyTotalPages;
        message.textContent = runs.total === 0
            ? "No recorded jobs match these filters yet."
            : `Loaded ${runs.items.length} print runs and ${events.items.length} recent events.`;
    } catch (error) {
        document.getElementById("history-runs").replaceChildren();
        document.getElementById("history-events").replaceChildren();
        document.getElementById("history-previous").disabled = true;
        document.getElementById("history-next").disabled = true;
        message.textContent = `${error.message}. Check that the history database is available.`;
    }
}

function setDashboardView(view) {
    const showHistory = view === "history";
    document.getElementById("live-view").hidden = showHistory;
    document.getElementById("history-view").hidden = !showHistory;
    document.getElementById("live-tab").classList.toggle("active", !showHistory);
    document.getElementById("live-tab").setAttribute("aria-selected", String(!showHistory));
    document.getElementById("history-tab").classList.toggle("active", showHistory);
    document.getElementById("history-tab").setAttribute("aria-selected", String(showHistory));
    if (showHistory) {
        loadHistory();
    }
}

async function refreshStatus() {
    const grid = document.getElementById("printers-grid");
    try {
        const response = await fetch(STATUS_URL, { cache: "no-store" });
        if (!response.ok) {
            throw new Error("Status request failed");
        }
        const printers = await response.json();
        if (!Array.isArray(printers)) {
            throw new Error("Status response was invalid");
        }
        updateHistoryPrinterOptions(printers);
        grid.replaceChildren(...printers.map(createPrinterCard));
        updateSummary(printers);
    } catch {
        const indicator = document.getElementById("status-indicator");
        indicator.classList.remove("connected");
        indicator.classList.add("error");
        document.getElementById("status-text").textContent = "Status unavailable";
    }
}

function applyLayout(layout) {
    if (!LAYOUTS.includes(layout)) {
        return;
    }
    const grid = document.getElementById("printers-grid");
    grid.classList.remove(...LAYOUTS.map((name) => `layout-${name}`));
    grid.classList.add(`layout-${layout}`);
    for (const button of document.querySelectorAll(".layout-btn")) {
        button.classList.toggle("active", button.dataset.layout === layout);
    }
    try {
        localStorage.setItem("preferred-layout", layout);
    } catch {
        // Layout selection still works when browser storage is unavailable.
    }
}

function resetLayout() {
    applyLayout("auto");
}

function loadLayoutPreference() {
    let layout = "auto";
    try {
        layout = localStorage.getItem("preferred-layout") || layout;
    } catch {
        // Use the default layout when browser storage is unavailable.
    }
    applyLayout(layout);
}

loadLayoutPreference();
refreshStatus();
window.setInterval(refreshStatus, REFRESH_INTERVAL_MS);
document.getElementById("live-tab").addEventListener(
    "click", () => setDashboardView("live")
);
document.getElementById("history-tab").addEventListener(
    "click", () => setDashboardView("history")
);
document.getElementById("history-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    historyPage = 1;
    loadHistory();
});
document.getElementById("history-previous").addEventListener("click", () => {
    historyPage = Math.max(1, historyPage - 1);
    loadHistory();
});
document.getElementById("history-next").addEventListener("click", () => {
    historyPage = Math.min(historyTotalPages, historyPage + 1);
    loadHistory();
});
