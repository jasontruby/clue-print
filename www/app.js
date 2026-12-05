"use strict";

const STATUS_URL = "/api/status/printers";
const CAMERA_STATE_URL = "/api/status/camera/state";
const HISTORY_RUNS_URL = "/api/status/history/runs";
const HISTORY_EVENTS_URL = "/api/status/history/events";
const HISTORY_EXPORT_URL = "/api/status/history/export.csv";
const HISTORY_HEALTH_URL = "/api/status/history/health";
const REFRESH_INTERVAL_MS = 5000;
const REQUEST_TIMEOUT_MS = 4000;
const HEALTH_INTERVAL_MS = 60000;
const CAMERA_STATE_INTERVAL_MS = 30000;
const CAMERA_REFRESH_INTERVAL_MS = 1500;
const CAMERA_SNAPSHOT_TIMEOUT_MS = 6000;
// The writer handles every status poll, so ten quiet minutes means it is stuck.
const HEALTH_QUIET_MS = 10 * 60 * 1000;
const HEALTH_BACKLOG = 1000;
const SAMPLE_LIMIT = 500;
// History queries can scan up to a year of records on a Raspberry Pi.
const HISTORY_TIMEOUT_MS = 12000;
// Three missed refreshes before cards are treated as stale.
const STALE_AFTER_MS = 15000;
const HISTORY_PAGE_SIZE = 50;
const MAX_EXPORT_ROWS = 10000;
const LAYOUTS = ["auto", "4", "2"];
const LEGACY_LAYOUTS = { "1x1": "2", "2x1": "2", "2x2": "2", "3x1": "4", "4x1": "4" };
// "Fit to screen" sizes rows so 30 tiles fill one screen; extra printers scroll below.
const TILES_PER_SCREEN = 30;
const FIT_MIN_COLUMNS = 5;
const FIT_MIN_ROW_PX = 120;

const STATE_META = {
    error: { label: "Error", glyph: "!", rank: 0 },
    offline: { label: "Offline", glyph: "○", rank: 1 },
    paused: { label: "Paused", glyph: "❚❚", rank: 2 },
    printing: { label: "Printing", glyph: "▶", rank: 3 },
    finished: { label: "Finished", glyph: "✓", rank: 4 },
    idle: { label: "Idle", glyph: "–", rank: 5 },
};
const ATTENTION_STATES = ["error", "offline", "paused"];

const HISTORY_FILTER_FIELDS = {
    printer_id: "history-printer",
    outcome: "history-outcome",
    state: "history-state",
    from: "history-from",
    to: "history-to",
    q: "history-query",
};

let historyPage = 1;
let historyTotalPages = 1;
let historyRequestId = 0;
let appliedHistoryFilters = null;
let printerOptionsSignature = "";

let lastStatusAt = null;
let lastFailure = "";
let statusInFlight = false;
let hasRenderedPrinters = false;
let lastPrinters = [];

let historyHealth = { level: "unknown", text: "Checking whether history is recording…" };
let sampleRetentionDays = null;
let healthInFlight = false;
let runDialogRequestId = 0;
let runDialogOpener = null;

let cameraStateInFlight = false;
let lastKnownCamerasEnabled = null;
let lastAnyCardCameraEnabled = null;
let cameraDialogPrinterId = null;
let cameraDialogOpener = null;
let cameraRequestId = 0;
let cameraFetchController = null;
let cameraRefreshTimer = null;
let cameraObjectUrl = null;
let cameraAutoRefresh = true;
let cameraPollingBlocked = false;
let cameraBlockReason = "";
let cameraLastFrameAt = null;

const timeFormatter = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
});

class StatusError extends Error {}

const HTTP_REASONS = {
    401: "the server asked for a login this dashboard does not use",
    403: "the server refused access from this screen",
    404: "the dashboard server does not have this feature",
    429: "the server is receiving too many requests",
};

async function readServerError(response) {
    try {
        const body = await response.json();
        if (body && typeof body.error === "string" && body.error.length <= 200) {
            return body.error;
        }
    } catch {
        // Fall back to the HTTP status when the body is not JSON.
    }
    return "";
}

async function fetchJson(url, timeoutMs = REQUEST_TIMEOUT_MS, readableStatuses = []) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
        const response = await fetch(url, { cache: "no-store", signal: controller.signal });
        if (!response.ok && !readableStatuses.includes(response.status)) {
            const detail = response.status === 400 || response.status === 503
                ? await readServerError(response)
                : "";
            const reason = HTTP_REASONS[response.status] || "the server returned an error";
            throw new StatusError(
                detail
                    ? `the server said: ${detail} (HTTP ${response.status})`
                    : `${reason} (HTTP ${response.status})`
            );
        }
        try {
            return await response.json();
        } catch {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
    } catch (error) {
        if (error instanceof StatusError) {
            throw error;
        }
        if (error.name === "AbortError") {
            throw new StatusError(
                `the server did not answer within ${timeoutMs / 1000} seconds`
            );
        }
        if (navigator.onLine === false) {
            throw new StatusError("this screen has no network connection");
        }
        throw new StatusError("this screen cannot reach the dashboard server");
    } finally {
        window.clearTimeout(timer);
    }
}

function textOrEmpty(value) {
    return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

function makeDetail(label, value) {
    const row = document.createElement("div");
    row.className = "printer-detail";
    const name = document.createElement("span");
    name.className = "printer-detail-label";
    name.textContent = label;
    const content = document.createElement("span");
    content.className = "printer-detail-value";
    // Job and material names may be in right-to-left scripts.
    content.dir = "auto";
    content.textContent = value;
    content.title = value;
    row.append(name, content);
    return row;
}

// Number(null) and Number("") are 0, which would show missing readings as real values.
function toFiniteNumber(value) {
    if (value === null || value === undefined || value === "") {
        return NaN;
    }
    return Number(value);
}

function formatTemperature(value) {
    const temperature = toFiniteNumber(value);
    return Number.isFinite(temperature) ? `${Math.round(temperature)}°C` : "—";
}

function formatDuration(value) {
    const minutes = toFiniteNumber(value);
    if (!Number.isFinite(minutes) || minutes < 0) {
        return "—";
    }
    const rounded = Math.round(minutes);
    if (rounded < 60) {
        return `${rounded} min`;
    }
    const hours = Math.floor(rounded / 60);
    const rest = rounded % 60;
    return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

function printerName(printer) {
    return textOrEmpty(printer.name).trim() || `Printer ${textOrEmpty(printer.id)}`.trim();
}

function displayState(printer) {
    if (!printer.online) {
        return "offline";
    }
    return Object.prototype.hasOwnProperty.call(STATE_META, printer.state)
        ? printer.state
        : "idle";
}

function makeStateBadge(state) {
    const meta = STATE_META[state];
    const badge = document.createElement("span");
    badge.className = `state-badge state-${state}`;
    const glyph = document.createElement("span");
    glyph.className = "state-glyph";
    glyph.setAttribute("aria-hidden", "true");
    glyph.textContent = meta.glyph;
    const label = document.createElement("span");
    label.textContent = meta.label;
    badge.append(glyph, label);
    return badge;
}

function canOpenPrinterCamera(printer, state) {
    const id = textOrEmpty(printer.id).trim();
    return (
        id !== "" &&
        printer.camera_enabled === true &&
        printer.camera_supported !== false &&
        state !== "offline"
    );
}

function createPrinterCard(printer) {
    const state = displayState(printer);
    const name = printerName(printer);
    const card = document.createElement("article");
    card.className = `camera-card printer-card is-${state}`;
    card.dataset.printerCard = "";
    card.dataset.state = state;
    card.setAttribute("aria-label", `${name}: ${STATE_META[state].label}`);

    const header = document.createElement("div");
    header.className = "camera-header";
    const title = document.createElement("h2");
    title.dir = "auto";
    title.textContent = name;
    title.title = name;
    const headerActions = document.createElement("div");
    headerActions.className = "camera-header-actions";
    if (canOpenPrinterCamera(printer, state)) {
        const cameraButton = document.createElement("button");
        cameraButton.type = "button";
        cameraButton.className = "camera-open-btn";
        cameraButton.dataset.cameraPrinterId = String(printer.id);
        cameraButton.textContent = "Camera";
        cameraButton.setAttribute("aria-label", `Open camera for ${name}`);
        cameraButton.addEventListener("click", () => openCameraDialog(printer, cameraButton));
        headerActions.append(cameraButton);
    }
    headerActions.append(makeStateBadge(state));
    header.append(title, headerActions);

    const details = document.createElement("div");
    details.className = "printer-status";

    if (state === "offline") {
        const note = document.createElement("p");
        note.className = "printer-note";
        note.textContent = "Not reporting. Check power and network.";
        details.append(note);
        card.append(header, details);
        return card;
    }

    const jobName = textOrEmpty(printer.job_name);
    if (jobName) {
        details.append(makeDetail("Job", jobName));
    }

    if (state === "printing" || state === "paused") {
        const progress = document.createElement("div");
        progress.className = "printer-progress";
        const bar = document.createElement("progress");
        bar.max = 100;
        bar.value = Math.max(0, Math.min(100, Number(printer.progress_pct) || 0));
        bar.setAttribute("aria-label", `${name} print progress`);
        const percentage = document.createElement("span");
        percentage.textContent = `${Math.round(bar.value)}%`;
        progress.append(bar, percentage);
        details.append(progress);
        details.append(makeDetail("Remaining", formatDuration(printer.remaining_mins)));
    }

    const temperatures = document.createElement("div");
    temperatures.className = "printer-temperatures";
    temperatures.append(
        makeDetail("Nozzle", formatTemperature(printer.nozzle_temp)),
        makeDetail("Bed", formatTemperature(printer.bed_temp))
    );
    details.append(temperatures);

    const materials = Array.isArray(printer.ams_slots)
        ? printer.ams_slots.filter((material) => material && typeof material === "object")
        : [];
    if (materials.length) {
        const slots = document.createElement("div");
        slots.className = "ams-slots";
        slots.setAttribute("aria-label", "Loaded materials");
        for (const material of materials) {
            const slot = document.createElement("span");
            slot.className = "ams-slot";
            slot.dir = "auto";
            slot.textContent = textOrEmpty(material.type) || textOrEmpty(material.name) || "Empty";
            if (/^[0-9A-F]{6}$/i.test(textOrEmpty(material.color))) {
                slot.style.borderLeftColor = `#${material.color}`;
            }
            slots.append(slot);
        }
        details.append(slots);
    }

    card.append(header, details);
    return card;
}

function renderGridMessage(text) {
    const grid = document.getElementById("printers-grid");
    const message = document.createElement("p");
    message.className = "grid-message";
    message.textContent = text;
    grid.replaceChildren(message);
    grid.setAttribute("aria-busy", "false");
}

function updateSummary(printers) {
    const counts = Object.fromEntries(Object.keys(STATE_META).map((state) => [state, 0]));
    for (const printer of printers) {
        counts[displayState(printer)] += 1;
    }
    const online = printers.length - counts.offline;
    const indicator = document.getElementById("status-indicator");
    indicator.classList.toggle("connected", online > 0);
    indicator.classList.toggle("error", online === 0);
    document.getElementById("status-text").textContent = printers.length === 0
        ? "No printers configured"
        : `${online} ${online === 1 ? "printer" : "printers"} online`;

    const attention = document.getElementById("farm-attention");
    const chips = ATTENTION_STATES
        .filter((state) => counts[state] > 0)
        .map((state) => {
            const chip = makeStateBadge(state);
            const count = counts[state];
            const word = state === "error" && count !== 1 ? "errors" : STATE_META[state].label.toLowerCase();
            chip.lastChild.textContent = `${count} ${word}`;
            return chip;
        });
    if (historyHealth.level === "down") {
        const chip = document.createElement("span");
        chip.className = "farm-history-chip";
        chip.textContent = "History not recording";
        chips.push(chip);
    }
    if (!chips.length && printers.length) {
        const clear = document.createElement("span");
        clear.className = "farm-clear";
        clear.textContent = "No printers need attention";
        chips.push(clear);
    }
    attention.replaceChildren(...chips);
    fitGridToScreen();
}

function updateHistoryPrinterOptions(printers) {
    const signature = printers.map((printer) => `${printer.id}:${printer.name}:${printer.model}`).join("|");
    // Rebuilding the list every refresh would close an open dropdown.
    if (signature === printerOptionsSignature) {
        return;
    }
    printerOptionsSignature = signature;
    const select = document.getElementById("history-printer");
    const selected = select.value;
    const options = [new Option("All printers", "")];
    for (const printer of printers) {
        const label = printer.model
            ? `${printerName(printer)} (${textOrEmpty(printer.model)})`
            : printerName(printer);
        options.push(new Option(label, textOrEmpty(printer.id)));
    }
    select.replaceChildren(...options);
    if (options.some((option) => option.value === selected)) {
        select.value = selected;
    }
}

function describeAge(ms) {
    const seconds = Math.max(0, Math.round(ms / 1000));
    if (seconds < 60) {
        return seconds === 1 ? "1 second ago" : `${seconds} seconds ago`;
    }
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) {
        return minutes === 1 ? "1 minute ago" : `${minutes} minutes ago`;
    }
    const hours = Math.floor(minutes / 60);
    if (hours < 48) {
        return hours === 1 ? "1 hour ago" : `${hours} hours ago`;
    }
    return `${Math.floor(hours / 24)} days ago`;
}

function renderFreshness() {
    const banner = document.getElementById("status-banner");
    const bannerText = document.getElementById("status-banner-text");
    const updated = document.getElementById("status-updated");
    const grid = document.getElementById("printers-grid");
    const now = Date.now();

    if (lastStatusAt === null) {
        if (!lastFailure) {
            return;
        }
        updated.textContent = "No status received yet";
        bannerText.textContent =
            `Live status is unavailable because ${lastFailure}. ` +
            `Retrying every ${REFRESH_INTERVAL_MS / 1000} seconds.`;
        banner.hidden = false;
        return;
    }

    const age = now - lastStatusAt;
    const stale = age > STALE_AFTER_MS;
    updated.textContent = stale
        ? `Last update ${timeFormatter.format(lastStatusAt)} · ${describeAge(age)}`
        : `Updated ${timeFormatter.format(lastStatusAt)}`;
    updated.classList.toggle("is-stale", stale);
    grid.classList.toggle("is-stale", stale);
    banner.hidden = !stale;
    if (stale) {
        const indicator = document.getElementById("status-indicator");
        indicator.classList.remove("connected");
        indicator.classList.add("error");
        // Keep this text stable while stale; the banner is a live region.
        bannerText.textContent =
            "Status stopped updating. " +
            `Cards show the last report from ${timeFormatter.format(lastStatusAt)}` +
            (lastFailure ? `, because ${lastFailure}.` : ".") +
            ` Retrying every ${REFRESH_INTERVAL_MS / 1000} seconds.`;
    }
}

async function refreshStatus() {
    if (statusInFlight) {
        return;
    }
    statusInFlight = true;
    const retry = document.getElementById("status-retry");
    retry.disabled = true;
    try {
        const payload = await fetchJson(STATUS_URL);
        if (!Array.isArray(payload)) {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
        // One malformed record should not blank the other printers.
        const printers = payload.filter((printer) => printer && typeof printer === "object");
        lastStatusAt = Date.now();
        lastFailure = "";
        updateHistoryPrinterOptions(printers);
        if (printers.length) {
            document.getElementById("printers-grid").replaceChildren(
                ...printers.map(createPrinterCard)
            );
            document.getElementById("printers-grid").setAttribute("aria-busy", "false");
        } else {
            renderGridMessage(
                "No printers are configured. Add printers on the dashboard host " +
                "as described in the README Setup section, then restart the dashboard."
            );
        }
        hasRenderedPrinters = true;
        lastPrinters = printers;
        const anyCameraEnabled = printers.some(
            (printer) => printer.camera_enabled === true && printer.camera_supported !== false
        );
        if (lastAnyCardCameraEnabled !== null && anyCameraEnabled !== lastAnyCardCameraEnabled) {
            refreshCameraServiceState();
        }
        lastAnyCardCameraEnabled = anyCameraEnabled;
        syncOpenCameraDialog(printers);
        updateSummary(printers);
        if (window.clueSounds) {
            window.clueSounds.notify(printers, displayState);
        }
    } catch (error) {
        lastFailure = error instanceof StatusError
            ? error.message
            : "the dashboard hit an unexpected error";
        if (!hasRenderedPrinters) {
            document.getElementById("status-indicator").classList.add("error");
            document.getElementById("status-text").textContent = "Status unavailable";
            renderGridMessage("Printer status could not be loaded yet.");
        }
    } finally {
        statusInFlight = false;
        retry.disabled = false;
        renderFreshness();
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

function formatLabel(value) {
    return typeof value === "string" ? value.replaceAll("_", " ") : value;
}

function makeHistoryCell(value) {
    const cell = document.createElement("td");
    if (value instanceof Node) {
        cell.append(value);
        return cell;
    }
    cell.dir = "auto";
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

function readHistoryFilters() {
    const filters = {};
    for (const [key, id] of Object.entries(HISTORY_FILTER_FIELDS)) {
        filters[key] = document.getElementById(id).value.trim();
    }
    return filters;
}

function sameFilters(left, right) {
    return Object.keys(HISTORY_FILTER_FIELDS).every((key) => left[key] === right[key]);
}

function filterParams(filters, keys, base = {}) {
    const params = new URLSearchParams(base);
    for (const key of keys) {
        if (filters[key]) {
            params.set(key, filters[key]);
        }
    }
    return params;
}

function setExportLink(id, href, blockedReason) {
    const link = document.getElementById(id);
    // A link without href is skipped by the keyboard and cannot download.
    if (href && !blockedReason) {
        link.href = href;
        link.removeAttribute("aria-disabled");
        link.removeAttribute("title");
    } else {
        link.removeAttribute("href");
        link.setAttribute("aria-disabled", "true");
        if (blockedReason) {
            link.title = blockedReason;
        }
    }
}

function updateHistoryExportLinks(filters, runTotal, eventTotal) {
    const shared = ["printer_id", "from", "to", "q"];
    const tooMany = "More than 10,000 rows match. Narrow the filters and select Search.";
    setExportLink(
        "history-export-runs",
        `${HISTORY_EXPORT_URL}?${filterParams(filters, [...shared, "outcome"], { kind: "runs" })}`,
        runTotal > MAX_EXPORT_ROWS ? tooMany : ""
    );
    setExportLink(
        "history-export-events",
        `${HISTORY_EXPORT_URL}?${filterParams(filters, [...shared, "state"], { kind: "events" })}`,
        eventTotal > MAX_EXPORT_ROWS ? tooMany : ""
    );
    const note = document.getElementById("history-export-note");
    note.textContent = runTotal > MAX_EXPORT_ROWS || eventTotal > MAX_EXPORT_ROWS
        ? "Too many matching rows to export. Narrow the printer or date range, then select Search."
        : "Exports contain every record matching the results shown below, up to 10,000 rows.";
}

function disableHistoryExports() {
    setExportLink("history-export-runs", "", "");
    setExportLink("history-export-events", "", "");
}

function updatePendingFilters() {
    const pending = appliedHistoryFilters !== null
        && !sameFilters(readHistoryFilters(), appliedHistoryFilters);
    document.getElementById("history-pending").hidden = !pending;
}

function hasActiveFilters(filters) {
    return Object.values(filters).some(Boolean);
}

async function loadHistory() {
    const filters = appliedHistoryFilters;
    const requestId = ++historyRequestId;
    const message = document.getElementById("history-message");
    const search = document.getElementById("history-search");
    message.textContent = "Loading history…";
    search.disabled = true;
    document.getElementById("history-previous").disabled = true;
    document.getElementById("history-next").disabled = true;
    disableHistoryExports();
    const keys = Object.keys(HISTORY_FILTER_FIELDS);
    const params = filterParams(filters, keys, {
        page: String(historyPage),
        page_size: String(HISTORY_PAGE_SIZE),
    });
    const eventParams = filterParams(filters, keys, { page: "1", page_size: "20" });
    try {
        const [runs, events] = await Promise.all([
            fetchJson(`${HISTORY_RUNS_URL}?${params}`, HISTORY_TIMEOUT_MS),
            fetchJson(`${HISTORY_EVENTS_URL}?${eventParams}`, HISTORY_TIMEOUT_MS),
        ]);
        if (requestId !== historyRequestId) {
            return;
        }
        if (!runs || !events || !Array.isArray(runs.items) || !Array.isArray(events.items)) {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
        const total = Number(runs.total) || 0;
        historyTotalPages = Math.max(1, Math.ceil(total / HISTORY_PAGE_SIZE));
        // Old records can expire while someone is paging; jump to the new last page.
        if (!runs.items.length && total > 0 && historyPage > historyTotalPages) {
            historyPage = historyTotalPages;
            search.disabled = false;
            loadHistory();
            return;
        }
        renderHistoryRows("history-runs", runs.items, [
            (row) => formatHistoryTime(row.started_at),
            (row) => row.printer_name,
            (row) => row.model,
            (row) => row.job_name,
            (row) => formatLabel(row.outcome),
            (row) => `${Math.round(Number(row.last_progress_pct) || 0)}%`,
            makeTimelineButton,
        ]);
        renderHistoryRows("history-events", events.items, [
            (row) => formatHistoryTime(row.occurred_at),
            (row) => row.printer_name,
            (row) => formatLabel(row.event_type),
            (row) => formatLabel(row.state),
            (row) => row.job_name,
            (row) => `${Math.round(Number(row.progress_pct) || 0)}%`,
        ]);
        const page = Number(runs.page) || historyPage;
        document.getElementById("history-page").textContent =
            `Page ${page} of ${historyTotalPages} · ${total.toLocaleString()} ` +
            (total === 1 ? "print run" : "print runs");
        document.getElementById("history-previous").disabled = page <= 1;
        document.getElementById("history-next").disabled = page >= historyTotalPages;
        const eventTotal = Number(events.total);
        updateHistoryExportLinks(
            filters,
            total,
            Number.isFinite(eventTotal) ? eventTotal : events.items.length
        );
        if (total > 0) {
            message.textContent =
                `Showing ${runs.items.length} of ${total.toLocaleString()} print runs ` +
                `and the ${events.items.length} most recent matching events.`;
        } else if (hasActiveFilters(filters)) {
            message.textContent =
                "No print runs match these filters. Clear a filter or widen the date range.";
        } else {
            message.textContent =
                "No print runs recorded yet. History starts when a printer reports a job.";
        }
    } catch (error) {
        if (requestId !== historyRequestId) {
            return;
        }
        document.getElementById("history-runs").replaceChildren();
        document.getElementById("history-events").replaceChildren();
        document.getElementById("history-page").textContent = "";
        document.getElementById("history-previous").disabled = true;
        document.getElementById("history-next").disabled = true;
        const reason = error instanceof StatusError ? error.message : "an unexpected error occurred";
        document.getElementById("history-export-note").textContent =
            "Exports are unavailable until history loads.";
        message.textContent =
            `History couldn't load because ${reason}. ` +
            "Check the filters and that the dashboard container is running, then select Search to try again.";
    } finally {
        if (requestId === historyRequestId) {
            search.disabled = false;
        }
    }
}

function describeRetention(data) {
    const samples = Number(data.sample_retention_days);
    const events = Number(data.event_retention_days);
    if (!Number.isFinite(samples) || !Number.isFinite(events)) {
        return "";
    }
    return ` Detailed samples are kept ${samples} days; events and finished print runs ${events} days.`;
}

function classifyHealth(data) {
    if (!data || typeof data !== "object") {
        return { level: "unknown", text: "Couldn't read the history recording status." };
    }
    const retentionDays = Number(data.sample_retention_days);
    sampleRetentionDays = Number.isFinite(retentionDays) ? retentionDays : null;
    const retention = describeRetention(data);
    if (data.available !== true) {
        const why = typeof data.error === "string" && data.error
            ? `${data.error.charAt(0).toUpperCase()}${data.error.slice(1).replace(/\.$/, "")}. `
            : "";
        return {
            level: "down",
            text: `History is not recording. ${why}Live status still works. ` +
                "Restart the dashboard container; if this keeps happening, check free disk space on the dashboard host.",
        };
    }
    const queued = Number(data.queued) || 0;
    if (queued > HEALTH_BACKLOG) {
        return {
            level: "warn",
            text: `History is falling behind: ${queued.toLocaleString()} updates are waiting to be saved.${retention}`,
        };
    }
    const quietSeconds = toFiniteNumber(data.seconds_since_recorded);
    if (!Number.isFinite(quietSeconds)) {
        return {
            level: "ok",
            text: `History is on and waiting for the first printer update since the dashboard started.${retention}`,
        };
    }
    const quietMs = quietSeconds * 1000;
    if (quietMs > HEALTH_QUIET_MS) {
        return {
            level: "warn",
            text: `History is on, but nothing has been saved for ${describeAge(quietMs).replace(/ ago$/, "")}. ` +
                `Check that printers are reporting.${retention}`,
        };
    }
    return { level: "ok", text: `History is recording. Last saved ${describeAge(quietMs)}.${retention}` };
}

function renderHealth() {
    const line = document.getElementById("history-health");
    line.dataset.health = historyHealth.level;
    document.getElementById("history-health-text").textContent = historyHealth.text;
}

async function refreshHealth() {
    if (healthInFlight) {
        return;
    }
    healthInFlight = true;
    const previousLevel = historyHealth.level;
    try {
        // 503 still carries the reason recording stopped.
        historyHealth = classifyHealth(await fetchJson(HISTORY_HEALTH_URL, REQUEST_TIMEOUT_MS, [503]));
    } catch (error) {
        const reason = error instanceof StatusError ? error.message : "an unexpected error occurred";
        historyHealth = { level: "unknown", text: `Couldn't check whether history is recording because ${reason}.` };
    } finally {
        healthInFlight = false;
        renderHealth();
        if (hasRenderedPrinters && previousLevel !== historyHealth.level) {
            updateSummary(lastPrinters);
        }
    }
}

function makeTimelineButton(row) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "history-timeline-button";
    button.textContent = "View timeline";
    const job = textOrEmpty(row.job_name) || "this print";
    const printer = textOrEmpty(row.printer_name);
    button.setAttribute("aria-label", `View timeline for ${job}${printer ? ` on ${printer}` : ""}`);
    button.addEventListener("click", () => openRunDialog(row, button));
    return button;
}

const SVG_NS = "http://www.w3.org/2000/svg";

function svgElement(name, attributes = {}) {
    const element = document.createElementNS(SVG_NS, name);
    for (const [key, value] of Object.entries(attributes)) {
        element.setAttribute(key, String(value));
    }
    return element;
}

function formatAxisTime(ms, spanMs) {
    const iso = new Date(ms).toISOString();
    return spanMs < 24 * 3600 * 1000
        ? `${iso.slice(11, 16)} UTC`
        : `${iso.slice(5, 10)} ${iso.slice(11, 16)}`;
}

function buildRunChart(points) {
    const width = 720;
    const height = 220;
    const left = 46;
    const right = 14;
    const top = 12;
    const bottom = 30;
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const first = points[0].time;
    const last = points[points.length - 1].time;
    const span = last - first;
    const x = (time) => left + (span > 0 ? ((time - first) / span) * plotWidth : plotWidth / 2);
    const y = (pct) => top + plotHeight - (Math.max(0, Math.min(100, pct)) / 100) * plotHeight;

    const svg = svgElement("svg", {
        viewBox: `0 0 ${width} ${height}`,
        class: "run-chart-svg",
        role: "img",
        "aria-label":
            `Progress went from ${Math.round(points[0].progress)}% to ` +
            `${Math.round(points[points.length - 1].progress)}% across ${points.length} samples. ` +
            "The recorded samples table below lists every value.",
    });

    // Background bands show when the printer was not printing normally;
    // consecutive samples in the same state merge into one band.
    for (let index = 0; index < points.length; index += 1) {
        const state = points[index].state;
        if (!["paused", "error", "offline"].includes(state)) {
            continue;
        }
        let stop = index;
        while (stop + 1 < points.length && points[stop + 1].state === state) {
            stop += 1;
        }
        const start = x(points[index].time);
        const end = stop + 1 < points.length ? x(points[stop + 1].time) : x(points[stop].time) + 4;
        svg.append(svgElement("rect", {
            x: start,
            y: top,
            width: Math.max(4, end - start),
            height: plotHeight,
            class: `run-band run-band-${state}`,
        }));
        index = stop;
    }

    for (const pct of [0, 50, 100]) {
        svg.append(svgElement("line", {
            x1: left, x2: width - right, y1: y(pct), y2: y(pct), class: "run-grid",
        }));
        const label = svgElement("text", {
            x: left - 8, y: y(pct) + 4, class: "run-axis-label", "text-anchor": "end",
        });
        label.textContent = `${pct}%`;
        svg.append(label);
    }
    const startLabel = svgElement("text", {
        x: left, y: height - 8, class: "run-axis-label", "text-anchor": "start",
    });
    startLabel.textContent = formatAxisTime(first, span);
    svg.append(startLabel);
    if (span > 0) {
        const endLabel = svgElement("text", {
            x: width - right, y: height - 8, class: "run-axis-label", "text-anchor": "end",
        });
        endLabel.textContent = formatAxisTime(last, span);
        svg.append(endLabel);
    }

    svg.append(svgElement("polyline", {
        points: points.map((point) => `${x(point.time).toFixed(1)},${y(point.progress).toFixed(1)}`).join(" "),
        class: "run-line",
    }));
    if (points.length <= 80) {
        for (const point of points) {
            svg.append(svgElement("circle", {
                cx: x(point.time), cy: y(point.progress), r: 3, class: "run-point",
            }));
        }
    }
    return svg;
}

function summarizeInterruptions(points) {
    const counts = { paused: 0, error: 0, offline: 0 };
    let previous = "";
    for (const point of points) {
        if (point.state in counts && point.state !== previous) {
            counts[point.state] += 1;
        }
        previous = point.state;
    }
    const parts = Object.entries(counts)
        .filter(([, count]) => count > 0)
        .map(([state, count]) => `${STATE_META[state].label.toLowerCase()} ${count}×`);
    return parts.length ? parts.join(", ") : "None recorded";
}

function renderRunSummary(points, truncated) {
    const summary = document.getElementById("run-summary");
    const nozzle = points.map((point) => point.nozzle).filter(Number.isFinite);
    const spanMinutes = (points[points.length - 1].time - points[0].time) / 60000;
    const items = [
        ["Samples", `${points.length.toLocaleString()}${truncated ? ` (first ${SAMPLE_LIMIT})` : ""}`],
        ["Recorded span", formatDuration(spanMinutes)],
        ["Progress", `${Math.round(points[0].progress)}% → ${Math.round(points[points.length - 1].progress)}%`],
        ["Interruptions", summarizeInterruptions(points)],
        ["Peak nozzle", nozzle.length ? formatTemperature(Math.max(...nozzle)) : "—"],
    ];
    summary.replaceChildren(...items.map(([label, value]) => {
        const item = document.createElement("div");
        const term = document.createElement("dt");
        term.textContent = label;
        const detail = document.createElement("dd");
        detail.textContent = value;
        item.append(term, detail);
        return item;
    }));
}

function setRunDialogMessage(text) {
    const message = document.getElementById("run-dialog-message");
    message.textContent = text;
    message.hidden = !text;
}

async function openRunDialog(row, opener) {
    const dialog = document.getElementById("run-dialog");
    const requestId = ++runDialogRequestId;
    runDialogOpener = opener;
    const job = textOrEmpty(row.job_name) || "Untitled print";
    const printer = textOrEmpty(row.printer_name) || "Unknown printer";
    document.getElementById("run-dialog-title").textContent = job;
    document.getElementById("run-dialog-meta").textContent =
        `${printer} · started ${formatHistoryTime(row.started_at)} · ${formatLabel(row.outcome) || "unknown outcome"}`;
    document.getElementById("run-dialog-body").hidden = true;
    setRunDialogMessage("Loading the recorded timeline…");
    if (!dialog.open) {
        dialog.showModal();
    }
    const runId = Number(row.id);
    if (!Number.isInteger(runId) || runId < 1) {
        setRunDialogMessage("This print run has no ID, so its timeline can't be loaded.");
        return;
    }
    try {
        const data = await fetchJson(`${HISTORY_RUNS_URL}/${runId}/samples`, HISTORY_TIMEOUT_MS);
        if (requestId !== runDialogRequestId) {
            return;
        }
        if (!data || !Array.isArray(data.items)) {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
        const points = data.items
            .filter((sample) => sample && typeof sample === "object")
            .map((sample) => ({
                time: Date.parse(sample.observed_at),
                state: typeof sample.state === "string" ? sample.state : "",
                progress: toFiniteNumber(sample.progress_pct),
                remaining: sample.remaining_mins,
                nozzle: toFiniteNumber(sample.nozzle_temp),
                bed: sample.bed_temp,
                observedAt: sample.observed_at,
            }))
            .filter((point) => Number.isFinite(point.time))
            .map((point) => ({ ...point, progress: Number.isFinite(point.progress) ? point.progress : 0 }));
        if (!points.length) {
            const kept = sampleRetentionDays ? `${sampleRetentionDays} days` : "a limited time";
            setRunDialogMessage(
                `No progress samples remain for this print run. Detailed samples are kept for ${kept}, ` +
                "while the run itself stays in the list longer."
            );
            return;
        }
        const truncated = data.items.length >= SAMPLE_LIMIT;
        renderRunSummary(points, truncated);
        document.getElementById("run-chart").replaceChildren(buildRunChart(points));
        renderHistoryRows("run-samples", points, [
            (point) => formatHistoryTime(point.observedAt),
            (point) => formatLabel(point.state),
            (point) => `${Math.round(point.progress)}%`,
            (point) => formatDuration(point.remaining),
            (point) => formatTemperature(point.nozzle),
            (point) => formatTemperature(point.bed),
        ]);
        setRunDialogMessage(truncated
            ? `This run has more than ${SAMPLE_LIMIT} samples; the chart shows the first ${SAMPLE_LIMIT}.`
            : "");
        document.getElementById("run-dialog-body").hidden = false;
    } catch (error) {
        if (requestId !== runDialogRequestId) {
            return;
        }
        const reason = error instanceof StatusError ? error.message : "an unexpected error occurred";
        setRunDialogMessage(`The timeline couldn't load because ${reason}. Close this window and try again.`);
    }
}

function closeRunDialog() {
    document.getElementById("run-dialog").close();
}

function cameraSnapshotUrl(printerId) {
    return `${STATUS_URL}/${encodeURIComponent(String(printerId))}/camera/snapshot`;
}

function renderCameraServiceStatus(enabled, supportedCount) {
    const status = document.getElementById("camera-service-status");
    if (!status) {
        return;
    }
    const isEnabled = enabled === true;
    status.dataset.cameraEnabled = String(isEnabled);
    status.textContent = isEnabled ? "Cameras: Enabled" : "Cameras: Off";
    if (isEnabled && Number.isFinite(supportedCount)) {
        status.title =
            `On-demand cameras enabled (${supportedCount} supported ` +
            `${supportedCount === 1 ? "printer" : "printers"}). Controlled from host admin console.`;
    } else {
        status.title = "Cameras are off by default. Controlled from host admin console.";
    }
}

async function refreshCameraServiceState() {
    if (cameraStateInFlight) {
        return;
    }
    cameraStateInFlight = true;
    try {
        const data = await fetchJson(CAMERA_STATE_URL, REQUEST_TIMEOUT_MS);
        if (data && typeof data === "object" && typeof data.enabled === "boolean") {
            lastKnownCamerasEnabled = data.enabled;
            renderCameraServiceStatus(data.enabled, toFiniteNumber(data.supported_count));
        }
    } catch {
        // Tolerate fallback cleanly if the camera state endpoint is unavailable.
        if (lastKnownCamerasEnabled === null) {
            renderCameraServiceStatus(false, NaN);
        }
    } finally {
        cameraStateInFlight = false;
    }
}

function setCameraDialogMessage(text) {
    const message = document.getElementById("camera-dialog-message");
    if (!message) {
        return;
    }
    message.textContent = text;
    message.hidden = !text;
}

function updateCameraFrameTime(timestampMs) {
    const label = document.getElementById("camera-frame-time");
    if (!label) {
        return;
    }
    if (timestampMs === null) {
        label.textContent = cameraPollingBlocked ? "Feed stopped" : "Waiting for frame…";
        return;
    }
    label.textContent = `Last frame ${timeFormatter.format(timestampMs)}`;
}

function updateCameraControls() {
    const toggleBtn = document.getElementById("camera-auto-toggle");
    const refreshBtn = document.getElementById("camera-refresh-btn");
    if (toggleBtn) {
        const active = cameraAutoRefresh && !cameraPollingBlocked;
        toggleBtn.disabled = cameraPollingBlocked;
        toggleBtn.setAttribute("aria-pressed", String(active));
        toggleBtn.textContent = active ? "Live" : "Paused";
        toggleBtn.setAttribute(
            "aria-label",
            active
                ? "Live auto-refresh on; select to pause"
                : "Auto-refresh paused; select to resume live refresh"
        );
    }
    if (refreshBtn) {
        refreshBtn.disabled = cameraPollingBlocked || cameraFetchController !== null;
    }
}

function clearCameraRefreshTimer() {
    if (cameraRefreshTimer !== null) {
        window.clearTimeout(cameraRefreshTimer);
        cameraRefreshTimer = null;
    }
}

function abortCameraFetch() {
    if (cameraFetchController) {
        cameraFetchController.abort();
        cameraFetchController = null;
    }
}

function clearCameraFeedImage() {
    const feed = document.getElementById("camera-feed");
    if (feed) {
        feed.hidden = true;
        feed.removeAttribute("src");
        feed.alt = "";
    }
    if (cameraObjectUrl) {
        URL.revokeObjectURL(cameraObjectUrl);
        cameraObjectUrl = null;
    }
}

function formatCameraDialogMeta(printer, state) {
    const parts = [];
    const model = textOrEmpty(printer.model).trim();
    if (model) {
        parts.push(model);
    }
    if (state === "offline") {
        parts.push("Printer offline");
    } else {
        const job = textOrEmpty(printer.job_name).trim();
        if (job) {
            if (state === "printing" || state === "paused") {
                const pct = Math.max(0, Math.min(100, Math.round(Number(printer.progress_pct) || 0)));
                parts.push(`${job} (${pct}%)`);
            } else {
                parts.push(job);
            }
        } else {
            parts.push("No active job");
        }
    }
    return parts.join(" · ");
}

function updateCameraDialogHeader(printer) {
    const state = displayState(printer);
    const name = printerName(printer);
    document.getElementById("camera-dialog-title").textContent = name;
    document.getElementById("camera-dialog-meta").textContent = formatCameraDialogMeta(printer, state);
    document.getElementById("camera-dialog-state").replaceChildren(makeStateBadge(state));
    return state;
}

function currentCameraPrinter() {
    if (cameraDialogPrinterId === null) {
        return null;
    }
    const targetId = String(cameraDialogPrinterId);
    return lastPrinters.find((printer) => String(printer.id) === targetId) || null;
}

function canScheduleCameraRefresh() {
    const dialog = document.getElementById("camera-dialog");
    return Boolean(
        dialog &&
        dialog.open &&
        cameraDialogPrinterId !== null &&
        cameraAutoRefresh &&
        !cameraPollingBlocked &&
        !document.hidden
    );
}

function scheduleCameraRefresh() {
    clearCameraRefreshTimer();
    if (!canScheduleCameraRefresh()) {
        return;
    }
    cameraRefreshTimer = window.setTimeout(() => {
        cameraRefreshTimer = null;
        if (canScheduleCameraRefresh()) {
            fetchCameraSnapshot();
        }
    }, CAMERA_REFRESH_INTERVAL_MS);
}

function stopCameraPolling(message, reason = "") {
    cameraPollingBlocked = true;
    cameraBlockReason = reason;
    cameraRequestId += 1;
    clearCameraRefreshTimer();
    abortCameraFetch();
    clearCameraFeedImage();
    cameraLastFrameAt = null;
    setCameraDialogMessage(message);
    updateCameraFrameTime(null);
    updateCameraControls();
}

async function fetchCameraSnapshot() {
    const dialog = document.getElementById("camera-dialog");
    if (!dialog || !dialog.open || cameraDialogPrinterId === null || cameraPollingBlocked) {
        return;
    }
    const printerId = cameraDialogPrinterId;
    clearCameraRefreshTimer();
    abortCameraFetch();

    const requestId = ++cameraRequestId;
    const controller = new AbortController();
    cameraFetchController = controller;
    let timedOut = false;
    const timeoutTimer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
    }, CAMERA_SNAPSHOT_TIMEOUT_MS);

    updateCameraControls();
    if (!cameraObjectUrl) {
        setCameraDialogMessage("Loading camera frame…");
    }

    try {
        const response = await fetch(cameraSnapshotUrl(printerId), {
            cache: "no-store",
            signal: controller.signal,
        });
        if (requestId !== cameraRequestId || !dialog.open) {
            return;
        }
        if (response.status === 403) {
            stopCameraPolling(
                "Cameras are disabled by the host administrator. Enable cameras from the host admin console.",
                "disabled"
            );
            lastKnownCamerasEnabled = false;
            renderCameraServiceStatus(false, NaN);
            refreshCameraServiceState();
            return;
        }
        if (response.status === 404) {
            stopCameraPolling(
                "Camera feed is not supported for this printer.",
                "unsupported"
            );
            return;
        }
        if (!response.ok) {
            const detail = response.status === 503 ? await readServerError(response) : "";
            if (requestId !== cameraRequestId || !dialog.open) {
                return;
            }
            const baseMessage = (detail || "Camera feed is currently unavailable").replace(/\.$/, "");
            const suffix = cameraAutoRefresh
                ? " Retrying automatically…"
                : " Select Refresh now to try again.";
            setCameraDialogMessage(
                cameraObjectUrl
                    ? `Latest frame unavailable (${baseMessage}).${suffix}`
                    : `${baseMessage}.${suffix}`
            );
            return;
        }
        const contentType = (response.headers.get("content-type") || "").toLowerCase();
        if (!contentType.startsWith("image/jpeg")) {
            setCameraDialogMessage(
                cameraAutoRefresh
                    ? "Camera returned an unexpected response. Retrying automatically…"
                    : "Camera returned an unexpected response. Select Refresh now to try again."
            );
            return;
        }
        const blob = await response.blob();
        if (requestId !== cameraRequestId || !dialog.open) {
            return;
        }
        if (!blob || blob.size === 0) {
            setCameraDialogMessage(
                cameraAutoRefresh
                    ? "Camera returned an empty frame. Retrying automatically…"
                    : "Camera returned an empty frame. Select Refresh now to try again."
            );
            return;
        }

        const nextUrl = URL.createObjectURL(blob);
        const previousUrl = cameraObjectUrl;
        cameraObjectUrl = nextUrl;

        const feed = document.getElementById("camera-feed");
        const printer = currentCameraPrinter();
        feed.alt = printer
            ? `Live camera snapshot from ${printerName(printer)}`
            : "Live printer camera snapshot";
        feed.src = nextUrl;
        feed.hidden = false;
        if (previousUrl) {
            URL.revokeObjectURL(previousUrl);
        }

        cameraLastFrameAt = Date.now();
        updateCameraFrameTime(cameraLastFrameAt);
        setCameraDialogMessage("");
    } catch (error) {
        if (requestId !== cameraRequestId || !dialog.open) {
            return;
        }
        if (error && error.name === "AbortError" && !timedOut) {
            return;
        }
        const reason = timedOut
            ? "Camera feed timed out"
            : navigator.onLine === false
                ? "This screen has no network connection"
                : "Camera feed is currently unavailable";
        const suffix = cameraAutoRefresh
            ? " Retrying automatically…"
            : " Select Refresh now to try again.";
        setCameraDialogMessage(
            cameraObjectUrl
                ? `Latest frame unavailable (${reason}).${suffix}`
                : `${reason}.${suffix}`
        );
    } finally {
        window.clearTimeout(timeoutTimer);
        if (cameraFetchController === controller) {
            cameraFetchController = null;
        }
        if (requestId === cameraRequestId && dialog.open) {
            updateCameraControls();
            scheduleCameraRefresh();
        }
    }
}

function syncOpenCameraDialog(printers) {
    const dialog = document.getElementById("camera-dialog");
    if (!dialog || !dialog.open || cameraDialogPrinterId === null) {
        return;
    }
    const targetId = String(cameraDialogPrinterId);
    const printer = printers.find((item) => String(item.id) === targetId);
    if (!printer) {
        stopCameraPolling("This printer is no longer listed on the dashboard.", "missing");
        return;
    }
    const state = updateCameraDialogHeader(printer);
    if (printer.camera_supported === false) {
        if (!cameraPollingBlocked || cameraBlockReason !== "unsupported") {
            stopCameraPolling("Camera feed is not supported for this printer.", "unsupported");
        }
        return;
    }
    if (printer.camera_enabled !== true) {
        if (!cameraPollingBlocked || cameraBlockReason !== "disabled") {
            stopCameraPolling(
                "Cameras have been disabled by the host administrator.",
                "disabled"
            );
            lastKnownCamerasEnabled = false;
            renderCameraServiceStatus(false, NaN);
            refreshCameraServiceState();
        }
        return;
    }
    if (state === "offline") {
        if (!cameraPollingBlocked || cameraBlockReason !== "offline") {
            stopCameraPolling(
                "Printer is offline. Camera feed is unavailable while offline.",
                "offline"
            );
        }
        return;
    }
    if (
        printer.camera_enabled === true &&
        cameraPollingBlocked &&
        (cameraBlockReason === "offline" || cameraBlockReason === "disabled")
    ) {
        cameraPollingBlocked = false;
        cameraBlockReason = "";
        updateCameraFrameTime(cameraLastFrameAt);
        updateCameraControls();
        if (canScheduleCameraRefresh()) {
            fetchCameraSnapshot();
        } else {
            setCameraDialogMessage("Camera available. Select Refresh now or Live to load frames.");
        }
    }
}

function openCameraDialog(printer, opener) {
    const dialog = document.getElementById("camera-dialog");
    if (!dialog) {
        return;
    }
    clearCameraRefreshTimer();
    abortCameraFetch();
    clearCameraFeedImage();

    cameraRequestId += 1;
    cameraDialogPrinterId = printer.id;
    cameraDialogOpener = opener || null;
    cameraAutoRefresh = true;
    cameraPollingBlocked = false;
    cameraBlockReason = "";
    cameraLastFrameAt = null;

    const state = updateCameraDialogHeader(printer);
    updateCameraFrameTime(null);
    updateCameraControls();

    if (!dialog.open) {
        dialog.showModal();
    }

    if (printer.camera_supported === false) {
        stopCameraPolling("Camera feed is not supported for this printer.", "unsupported");
        return;
    }
    if (printer.camera_enabled !== true) {
        stopCameraPolling(
            "Cameras are disabled by the host administrator. Enable cameras from the host admin console.",
            "disabled"
        );
        return;
    }
    if (state === "offline") {
        stopCameraPolling("Printer is offline. Camera feed is unavailable while offline.", "offline");
        return;
    }
    fetchCameraSnapshot();
}

function closeCameraDialog() {
    const dialog = document.getElementById("camera-dialog");
    if (dialog && dialog.open) {
        dialog.close();
    }
}

function restoreCameraDialogFocus(opener, printerId) {
    if (opener && opener.isConnected) {
        opener.focus();
        return;
    }
    if (printerId !== null && printerId !== undefined) {
        const targetId = String(printerId);
        for (const button of document.querySelectorAll(".camera-open-btn")) {
            if (button.dataset.cameraPrinterId === targetId) {
                button.focus();
                return;
            }
        }
    }
}

function handleCameraDialogClose() {
    const closingPrinterId = cameraDialogPrinterId;
    const opener = cameraDialogOpener;
    cameraRequestId += 1;
    cameraDialogPrinterId = null;
    cameraDialogOpener = null;
    cameraPollingBlocked = false;
    cameraBlockReason = "";
    cameraLastFrameAt = null;
    clearCameraRefreshTimer();
    abortCameraFetch();
    clearCameraFeedImage();
    setCameraDialogMessage("");
    const frameTime = document.getElementById("camera-frame-time");
    if (frameTime) {
        frameTime.textContent = "";
    }
    restoreCameraDialogFocus(opener, closingPrinterId);
}

function handleCameraVisibilityChange() {
    const dialog = document.getElementById("camera-dialog");
    if (!dialog || !dialog.open || cameraDialogPrinterId === null || cameraPollingBlocked) {
        return;
    }
    if (document.hidden) {
        cameraRequestId += 1;
        clearCameraRefreshTimer();
        abortCameraFetch();
        updateCameraControls();
    } else if (cameraAutoRefresh) {
        fetchCameraSnapshot();
    }
}

function submitHistorySearch() {
    const filters = readHistoryFilters();
    const message = document.getElementById("history-message");
    if (filters.from && filters.to && filters.from > filters.to) {
        message.textContent = "The From date is after the Through date. Swap the dates and search again.";
        document.getElementById("history-from").focus();
        return;
    }
    appliedHistoryFilters = filters;
    historyPage = 1;
    updatePendingFilters();
    loadHistory();
}

function setDashboardView(view) {
    const showHistory = view === "history";
    const liveTab = document.getElementById("live-tab");
    const historyTab = document.getElementById("history-tab");
    document.getElementById("live-view").hidden = showHistory;
    document.getElementById("history-view").hidden = !showHistory;
    document.getElementById("layout-controls").hidden = showHistory;
    for (const [tab, selected] of [[liveTab, !showHistory], [historyTab, showHistory]]) {
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
        tab.tabIndex = selected ? 0 : -1;
    }
    if (showHistory && appliedHistoryFilters === null) {
        submitHistorySearch();
    }
    if (showHistory) {
        refreshHealth();
    } else {
        fitGridToScreen();
    }
}

function fitGridToScreen() {
    const grid = document.getElementById("printers-grid");
    const style = window.getComputedStyle(grid);
    const columns = style.gridTemplateColumns.split(" ").filter(Boolean).length;
    let rowHeight = 0;
    if (grid.classList.contains("layout-auto") && !grid.closest("[hidden]") && columns >= FIT_MIN_COLUMNS) {
        const rows = Math.ceil(TILES_PER_SCREEN / columns);
        const gap = parseFloat(style.rowGap) || 0;
        const bottom = parseFloat(style.paddingBottom) || 0;
        const top = grid.getBoundingClientRect().top + window.scrollY;
        rowHeight = Math.floor((window.innerHeight - top - bottom - gap * (rows - 1)) / rows);
    }
    if (rowHeight >= FIT_MIN_ROW_PX) {
        grid.style.setProperty("--fit-row-height", `${rowHeight}px`);
        grid.classList.add("fit-rows");
    } else {
        grid.style.removeProperty("--fit-row-height");
        grid.classList.remove("fit-rows");
    }
}

function applyLayout(layout) {
    const resolved = LAYOUTS.includes(layout) ? layout : (LEGACY_LAYOUTS[layout] || "auto");
    const grid = document.getElementById("printers-grid");
    grid.classList.remove(...LAYOUTS.map((name) => `layout-${name}`));
    grid.classList.add(`layout-${resolved}`);
    for (const button of document.querySelectorAll(".layout-btn")) {
        const pressed = button.dataset.layout === resolved;
        button.classList.toggle("active", pressed);
        button.setAttribute("aria-pressed", String(pressed));
    }
    try {
        localStorage.setItem("preferred-layout", resolved);
    } catch {
        // Layout selection still works when browser storage is unavailable.
    }
    fitGridToScreen();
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

for (const button of document.querySelectorAll(".layout-btn")) {
    button.addEventListener("click", () => applyLayout(button.dataset.layout));
}
document.getElementById("status-retry").addEventListener("click", refreshStatus);
document.getElementById("live-tab").addEventListener("click", () => setDashboardView("live"));
document.getElementById("history-tab").addEventListener("click", () => setDashboardView("history"));
document.querySelector(".view-tabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        return;
    }
    event.preventDefault();
    const toHistory = event.key === "ArrowRight" || event.key === "End";
    setDashboardView(toHistory ? "history" : "live");
    document.getElementById(toHistory ? "history-tab" : "live-tab").focus();
});
document.getElementById("history-filters").addEventListener("submit", (event) => {
    event.preventDefault();
    submitHistorySearch();
});
document.getElementById("history-filters").addEventListener("input", updatePendingFilters);
document.getElementById("history-filters").addEventListener("change", updatePendingFilters);
document.getElementById("history-clear").addEventListener("click", () => {
    document.getElementById("history-filters").reset();
    submitHistorySearch();
});
document.getElementById("history-previous").addEventListener("click", () => {
    historyPage = Math.max(1, historyPage - 1);
    loadHistory();
});
document.getElementById("history-next").addEventListener("click", () => {
    historyPage = Math.min(historyTotalPages, historyPage + 1);
    loadHistory();
});
document.getElementById("run-dialog-close").addEventListener("click", closeRunDialog);
document.getElementById("run-dialog").addEventListener("click", (event) => {
    // A click on the backdrop targets the dialog element itself.
    if (event.target === event.currentTarget) {
        closeRunDialog();
    }
});
document.getElementById("run-dialog").addEventListener("close", () => {
    runDialogRequestId += 1;
    if (runDialogOpener && runDialogOpener.isConnected) {
        runDialogOpener.focus();
    }
    runDialogOpener = null;
});
document.getElementById("camera-dialog-close").addEventListener("click", closeCameraDialog);
document.getElementById("camera-dialog").addEventListener("click", (event) => {
    if (event.target !== event.currentTarget) {
        return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    const outside =
        event.clientX < rect.left ||
        event.clientX > rect.right ||
        event.clientY < rect.top ||
        event.clientY > rect.bottom;
    if (outside) {
        closeCameraDialog();
    }
});
document.getElementById("camera-dialog").addEventListener("close", handleCameraDialogClose);
document.getElementById("camera-auto-toggle").addEventListener("click", () => {
    if (cameraPollingBlocked) {
        return;
    }
    cameraAutoRefresh = !cameraAutoRefresh;
    if (!cameraAutoRefresh) {
        cameraRequestId += 1;
        clearCameraRefreshTimer();
        abortCameraFetch();
        updateCameraControls();
        if (!cameraObjectUrl) {
            setCameraDialogMessage("Auto-refresh paused. Select Refresh now to load a frame.");
        }
    } else {
        updateCameraControls();
        fetchCameraSnapshot();
    }
});
document.getElementById("camera-refresh-btn").addEventListener("click", () => {
    if (cameraPollingBlocked) {
        return;
    }
    fetchCameraSnapshot();
});
document.getElementById("camera-feed").addEventListener("error", () => {
    const dialog = document.getElementById("camera-dialog");
    if (!dialog || !dialog.open || !cameraObjectUrl) {
        return;
    }
    clearCameraFeedImage();
    setCameraDialogMessage(
        cameraAutoRefresh
            ? "Camera frame could not be displayed. Retrying automatically…"
            : "Camera frame could not be displayed. Select Refresh now to try again."
    );
});

loadLayoutPreference();
window.addEventListener("resize", fitGridToScreen);
if ("ResizeObserver" in window) {
    const fitObserver = new ResizeObserver(fitGridToScreen);
    fitObserver.observe(document.querySelector(".farm-header"));
    fitObserver.observe(document.getElementById("status-banner"));
}
refreshStatus();
refreshHealth();
refreshCameraServiceState();
window.setInterval(refreshStatus, REFRESH_INTERVAL_MS);
window.setInterval(refreshHealth, HEALTH_INTERVAL_MS);
window.setInterval(refreshCameraServiceState, CAMERA_STATE_INTERVAL_MS);
window.setInterval(renderFreshness, 1000);
// Browsers slow timers in background tabs; catch up as soon as the screen is shown.
document.addEventListener("visibilitychange", () => {
    handleCameraVisibilityChange();
    if (document.visibilityState === "visible") {
        refreshStatus();
        refreshHealth();
        refreshCameraServiceState();
    }
});
window.addEventListener("online", () => {
    refreshStatus();
    refreshHealth();
    refreshCameraServiceState();
    if (canScheduleCameraRefresh() && cameraFetchController === null) {
        fetchCameraSnapshot();
    }
});
window.addEventListener("pagehide", () => {
    clearCameraRefreshTimer();
    abortCameraFetch();
    clearCameraFeedImage();
});
