"use strict";

const STATUS_URL = "/api/status/printers";
const FARM_SUMMARY_URL = "/api/farm/summary";
const SCHEDULE_URL = "/api/schedule";
const HISTORY_RUNS_URL = "/api/status/history/runs";
const HISTORY_EVENTS_URL = "/api/status/history/events";
const HISTORY_EXPORT_URL = "/api/status/history/export.csv";
const HISTORY_HEALTH_URL = "/api/status/history/health";
const REFRESH_INTERVAL_MS = 5000;
const REQUEST_TIMEOUT_MS = 4000;
const HEALTH_INTERVAL_MS = 60000;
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
const SORT_MODES = ["default", "custom", "attention", "printing", "finishing", "idle", "down", "name", "model"];
const CUSTOM_SORT_STORAGE_KEY = "custom-printer-order";
let currentSort = "default";
let customSortOrder = [];
let isDraggingCard = false;
let pendingGridRender = false;
let suppressCardClickUntil = 0;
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
    hms_error: { label: "HMS Error", glyph: "!", rank: 0 },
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
let scheduleInFlight = false;
let appliedHistoryFilters = null;
let printerOptionsSignature = "";

let lastStatusAt = null;
let lastStatusEtag = "";
let lastFailure = "";
let activeDashboardView = "live";
const BACKGROUND_TAB_REFRESH_MS = 30000;
let statusInFlight = false;
let hasRenderedPrinters = false;
let lastPrinters = [];

let historyHealth = { level: "unknown", text: "Checking whether history is recording…" };
let sampleRetentionDays = null;
let healthInFlight = false;
let runDialogRequestId = 0;
let runDialogOpener = null;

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

function makeStateBadge(state, badgeLabel = STATE_META[state].label) {
    const meta = STATE_META[state];
    const badge = document.createElement("span");
    badge.className = `state-badge state-${state}`;
    const glyph = document.createElement("span");
    glyph.className = "state-glyph";
    glyph.setAttribute("aria-hidden", "true");
    glyph.textContent = meta.glyph;
    const label = document.createElement("span");
    label.textContent = badgeLabel;
    badge.append(glyph, label);
    return badge;
}

function buildPrinterDetails(printer, state, name, connection) {
    const details = document.createElement("div");
    details.className = "printer-status";

    if (printer.is_down) {
        const downNote = document.createElement("p");
        downNote.className = "printer-note maintenance-note";
        const downLabel = document.createElement("strong");
        downLabel.textContent = "Marked Down";
        downNote.append(downLabel);
        const reason = textOrEmpty(printer.down_reason).trim();
        if (reason) {
            const detail = document.createElement("span");
            detail.textContent = reason;
            downNote.append(detail);
        }
        details.append(downNote);
    }

    if (connection && connection.code !== "reporting") {
        const note = document.createElement("p");
        note.className = "printer-note connection-note";
        const label = document.createElement("strong");
        label.textContent = textOrEmpty(connection.label);
        const guidance = document.createElement("span");
        guidance.textContent = textOrEmpty(connection.detail);
        note.append(label, guidance);
        if (connection.last_report_age_seconds !== null) {
            const age = toFiniteNumber(connection.last_report_age_seconds);
            if (Number.isFinite(age)) {
                const lastReport = document.createElement("span");
                lastReport.textContent = `Last report ${formatDuration(age / 60)} ago`;
                note.append(lastReport);
            }
        }
        details.append(note);
    } else if (state === "offline") {
        const note = document.createElement("p");
        note.className = "printer-note";
        note.textContent = "Not reporting. Check power and network.";
        details.append(note);
    }

    if (state === "offline" || (connection && connection.code !== "reporting" && !printer.last_updated)) {
        return details;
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

    return details;
}

function makeCardActions(printer) {
    const actions = document.createElement("div");
    actions.className = "printer-card-actions";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "card-maintenance-btn";
    button.dataset.maintenancePrinter = String(printer.id);
    button.textContent = printer.is_down ? "Mark Active" : "Mark Down";
    actions.append(button);
    return actions;
}

function createPrinterCard(printer) {
    const state = displayState(printer);
    const name = printerName(printer);
    const connection = printer.connection && typeof printer.connection === "object"
        ? printer.connection
        : null;
    const badgeLabel = printer.online && connection && !printer.last_updated
        ? "No report"
        : STATE_META[state].label;
    const card = document.createElement("article");
    card.className = `camera-card printer-card is-${state}${printer.is_down ? " is-down" : ""}`;
    card.dataset.printerCard = "";
    card.dataset.printerId = String(printer.id);
    card.dataset.state = state;
    card.setAttribute("aria-label", `${name}: ${badgeLabel}`);

    const header = document.createElement("div");
    header.className = "camera-header";
    const title = document.createElement("h2");
    title.dir = "auto";
    title.textContent = name;
    title.title = name;
    header.append(title, makeStateBadge(state, badgeLabel));

    const snapshot = document.createElement("figure");
    snapshot.className = "printer-snapshot";
    snapshot.dataset.snapshotPrinter = String(printer.id);
    const image = document.createElement("img");
    image.src = "assets/cursed-benchy.jpg";
    image.alt = "Placeholder: a cursed Benchy on a build plate, not a camera capture";
    image.width = 640;
    image.height = 360;
    image.draggable = false;
    const caption = document.createElement("figcaption");
    snapshot.append(image, caption);

    const details = buildPrinterDetails(printer, state, name, connection);
    const actions = makeCardActions(printer);
    card.append(header, snapshot, details, actions);
    return card;
}

function patchPrinterCard(card, printer) {
    const state = displayState(printer);
    const name = printerName(printer);
    const connection = printer.connection && typeof printer.connection === "object"
        ? printer.connection
        : null;
    const badgeLabel = printer.online && connection && !printer.last_updated
        ? "No report"
        : STATE_META[state].label;

    card.className = `camera-card printer-card is-${state}${printer.is_down ? " is-down" : ""}`;
    card.dataset.state = state;
    card.setAttribute("aria-label", `${name}: ${badgeLabel}`);

    const header = card.querySelector(".camera-header");
    if (header) {
        const title = header.querySelector("h2");
        if (title) {
            title.textContent = name;
            title.title = name;
        }
        const existingBadge = header.querySelector(".state-badge");
        const nextBadge = makeStateBadge(state, badgeLabel);
        if (existingBadge) {
            existingBadge.replaceWith(nextBadge);
        } else {
            header.append(nextBadge);
        }
    }

    const existingDetails = card.querySelector(".printer-status");
    const nextDetails = buildPrinterDetails(printer, state, name, connection);
    if (existingDetails) {
        existingDetails.replaceWith(nextDetails);
    } else {
        card.append(nextDetails);
    }

    const btn = card.querySelector(".card-maintenance-btn");
    if (btn) {
        btn.dataset.maintenancePrinter = String(printer.id);
        btn.textContent = printer.is_down ? "Mark Active" : "Mark Down";
    }
}

function compareNames(a, b) {
    return printerName(a).localeCompare(printerName(b), undefined, { sensitivity: "base", numeric: true });
}

function normalizeCustomOrder(order) {
    if (!Array.isArray(order)) {
        return [];
    }
    const seen = new Set();
    const result = [];
    for (const item of order) {
        if (item === null || item === undefined) {
            continue;
        }
        const key = String(item).trim();
        if (!key || seen.has(key)) {
            continue;
        }
        seen.add(key);
        result.push(key);
    }
    return result;
}

function reconcileCustomOrder(savedOrder, printers) {
    if (!Array.isArray(printers)) {
        return [];
    }
    const validIds = new Set(printers.map((printer) => String(printer.id)));
    const cleaned = normalizeCustomOrder(savedOrder).filter((id) => validIds.has(id));
    const present = new Set(cleaned);
    for (const printer of printers) {
        const id = String(printer.id);
        if (!present.has(id)) {
            cleaned.push(id);
            present.add(id);
        }
    }
    return cleaned;
}

function sortPrinters(printers, mode = currentSort, customOrder = customSortOrder) {
    if (!Array.isArray(printers) || mode === "default" || !SORT_MODES.includes(mode)) {
        return Array.isArray(printers) ? [...printers] : [];
    }
    const list = [...printers];
    if (mode === "custom") {
        const normalized = normalizeCustomOrder(customOrder);
        if (!normalized.length) {
            return list;
        }
        const rankById = new Map(normalized.map((id, idx) => [id, idx]));
        list.sort((a, b) => {
            const ra = rankById.has(String(a.id)) ? rankById.get(String(a.id)) : Infinity;
            const rb = rankById.has(String(b.id)) ? rankById.get(String(b.id)) : Infinity;
            return ra - rb;
        });
        return list;
    }
    const attentionRank = (p) => {
        const s = displayState(p);
        if (s === "hms_error" || s === "error") return 0;
        if (s === "paused") return 1;
        if (p.is_down) return 2;
        if (s === "offline") return 3;
        if (s === "printing") return 4;
        if (s === "finished") return 5;
        return 6;
    };
    const printingRank = (p) => {
        if (p.is_down) return 6;
        const s = displayState(p);
        if (s === "printing") return 0;
        if (s === "paused") return 1;
        if (s === "finished") return 2;
        if (s === "idle") return 3;
        if (s === "error" || s === "hms_error") return 4;
        return 5;
    };
    const idleRank = (p) => {
        if (p.is_down) return 6;
        const s = displayState(p);
        if (s === "idle") return 0;
        if (s === "finished") return 1;
        if (s === "paused") return 2;
        if (s === "printing") return 3;
        if (s === "error" || s === "hms_error") return 4;
        return 5;
    };
    const remainingValue = (p) => {
        const s = displayState(p);
        if (p.is_down || (s !== "printing" && s !== "paused")) return Infinity;
        const mins = toFiniteNumber(p.remaining_mins);
        return Number.isFinite(mins) && mins >= 0 ? mins : Infinity;
    };

    list.sort((a, b) => {
        if (mode === "attention") {
            return attentionRank(a) - attentionRank(b) || compareNames(a, b);
        }
        if (mode === "printing") {
            const diff = printingRank(a) - printingRank(b);
            if (diff !== 0) return diff;
            if (printingRank(a) === 0) {
                const pa = toFiniteNumber(a.progress_pct);
                const pb = toFiniteNumber(b.progress_pct);
                const progDiff = (Number.isFinite(pb) ? pb : -1) - (Number.isFinite(pa) ? pa : -1);
                if (progDiff !== 0) return progDiff;
            }
            return compareNames(a, b);
        }
        if (mode === "finishing") {
            const ra = remainingValue(a);
            const rb = remainingValue(b);
            if (ra !== rb) return ra - rb;
            return printingRank(a) - printingRank(b) || compareNames(a, b);
        }
        if (mode === "idle") {
            return idleRank(a) - idleRank(b) || compareNames(a, b);
        }
        if (mode === "down") {
            const da = a.is_down ? 0 : 1;
            const db = b.is_down ? 0 : 1;
            return da - db || attentionRank(a) - attentionRank(b) || compareNames(a, b);
        }
        if (mode === "name") {
            return compareNames(a, b);
        }
        if (mode === "model") {
            const ma = textOrEmpty(a.model).toUpperCase();
            const mb = textOrEmpty(b.model).toUpperCase();
            return ma.localeCompare(mb) || compareNames(a, b);
        }
        return 0;
    });
    return list;
}

function renderPrintersGrid(printers) {
    if (isDraggingCard) {
        pendingGridRender = true;
        return;
    }
    const ordered = sortPrinters(printers, currentSort, customSortOrder);
    const grid = document.getElementById("printers-grid");
    const existingById = new Map();
    for (const node of Array.from(grid.children)) {
        if (node.dataset && node.dataset.printerId) {
            existingById.set(node.dataset.printerId, node);
        } else {
            node.remove();
        }
    }
    const desiredIds = new Set();
    ordered.forEach((printer, index) => {
        const idKey = String(printer.id);
        desiredIds.add(idKey);
        let card = existingById.get(idKey);
        if (card) {
            patchPrinterCard(card, printer);
        } else {
            card = createPrinterCard(printer);
        }
        const currentAtPosition = grid.children[index];
        if (currentAtPosition !== card) {
            grid.insertBefore(card, currentAtPosition || null);
        }
    });
    for (const [idKey, node] of existingById.entries()) {
        if (!desiredIds.has(idKey)) {
            node.remove();
        }
    }
    grid.setAttribute("aria-busy", "false");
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
        if (!printer.is_down) {
            counts[displayState(printer)] += 1;
        }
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
    const downCount = printers.filter((printer) => printer.is_down).length;
    if (downCount) {
        const downChip = document.createElement("span");
        downChip.className = "farm-down-chip";
        downChip.textContent = `${downCount} down`;
        attention.append(downChip);
    }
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

function updateFinishingSummary(printers) {
    const target = document.getElementById("farm-finishing");
    if (!target) {
        return;
    }
    const items = printers
        .filter((printer) => {
            if (printer.is_down) {
                return false;
            }
            const state = displayState(printer);
            const remaining = toFiniteNumber(printer.remaining_mins);
            return (state === "printing" || state === "paused") && Number.isFinite(remaining) && remaining > 0 && remaining <= 60;
        })
        .map((printer) => ({
            name: printerName(printer),
            remaining_minutes: Math.round(toFiniteNumber(printer.remaining_mins)),
        }))
        .sort((a, b) => a.remaining_minutes - b.remaining_minutes || a.name.localeCompare(b.name));
    target.textContent = items.length
        ? `Finishing within 1 hour: ${items.map((item) =>
            `${item.name} (${item.remaining_minutes} min)`
        ).join(", ")}`
        : "No printers finishing within 1 hour";
}

async function fetchStatusConditional() {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    const headers = hasRenderedPrinters && lastStatusEtag
        ? { "If-None-Match": lastStatusEtag }
        : {};
    try {
        const response = await fetch(STATUS_URL, {
            cache: "no-store",
            headers,
            signal: controller.signal,
        });
        if (response.status === 304) {
            return { notModified: true, payload: null, etag: lastStatusEtag };
        }
        if (!response.ok) {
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
        const etag = response.headers.get("ETag") || "";
        try {
            return { notModified: false, payload: await response.json(), etag };
        } catch {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
    } catch (error) {
        if (error instanceof StatusError) {
            throw error;
        }
        if (error && error.name === "AbortError") {
            throw new StatusError("the server took too long to respond");
        }
        throw new StatusError(
            navigator.onLine === false
                ? "this screen is offline"
                : "the status server could not be reached"
        );
    } finally {
        window.clearTimeout(timer);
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
        const { notModified, payload, etag } = await fetchStatusConditional();
        if (notModified) {
            lastStatusAt = Date.now();
            lastFailure = "";
            return;
        }
        if (!Array.isArray(payload)) {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
        lastStatusEtag = etag;
        // One malformed record should not blank the other printers.
        const printers = payload.filter((printer) => printer && typeof printer === "object");
        lastStatusAt = Date.now();
        lastFailure = "";
        updateHistoryPrinterOptions(printers);
        if (printers.length) {
            renderPrintersGrid(printers);
        } else {
            renderGridMessage(
                "No printers are configured. Add printers on the dashboard host " +
                "as described in the README Setup section, then restart the dashboard."
            );
        }
        hasRenderedPrinters = true;
        lastPrinters = printers;
        if (window.CameraSnapshots) {
            window.CameraSnapshots.sync(printers);
        }
        updateSummary(printers);
        updateFinishingSummary(printers);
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

function scheduleCell(row, value, options = {}) {
    const cell = document.createElement("td");
    if (options.status) {
        const badge = document.createElement("span");
        badge.className = "schedule-risk";
        badge.dataset.status = String(value).toLowerCase();
        badge.textContent = textOrEmpty(value);
        cell.append(badge);
    } else if (options.link) {
        const link = safeAsanaLink(options.link);
        if (link) {
            const anchor = document.createElement("a");
            anchor.href = link;
            anchor.target = "_blank";
            anchor.rel = "noopener noreferrer";
            anchor.textContent = textOrEmpty(value);
            cell.append(anchor);
        } else {
            cell.textContent = textOrEmpty(value);
        }
    } else {
        cell.textContent = textOrEmpty(value);
    }
    if (options.numeric) {
        cell.classList.add("schedule-number");
    }
    row.append(cell);
    return cell;
}

function safeAsanaLink(value) {
    try {
        const url = new URL(value);
        if (url.protocol === "https:" &&
            (url.hostname === "asana.com" || url.hostname.endsWith(".asana.com"))) {
            return url.href;
        }
    } catch {
        // A task without a valid Asana link remains readable as plain text.
    }
    return "";
}

function formatScheduleDay(value) {
    if (!value) {
        return "—";
    }
    const day = new Date(`${value}T12:00:00`);
    return Number.isNaN(day.getTime())
        ? textOrEmpty(value)
        : new Intl.DateTimeFormat(undefined, {
            weekday: "short",
            month: "short",
            day: "numeric",
        }).format(day);
}

function formatScheduleTime(value) {
    if (!value) {
        return "—";
    }
    const time = new Date(value);
    return Number.isNaN(time.getTime())
        ? "—"
        : new Intl.DateTimeFormat(undefined, {
            month: "short",
            day: "numeric",
            hour: "numeric",
            minute: "2-digit",
        }).format(time);
}

function renderScheduleRows(elementId, rows, renderRow) {
    const body = document.getElementById(elementId);
    body.replaceChildren();
    for (const data of rows) {
        const row = document.createElement("tr");
        renderRow(row, data);
        body.append(row);
    }
}

function renderSchedule(data) {
    renderScheduleRows("schedule-capacity", data.capacity, (row, item) => {
        scheduleCell(row, formatScheduleDay(item.day));
        scheduleCell(row, `${Number(item.available_hours).toFixed(1)} h`, { numeric: true });
        scheduleCell(row, `${Number(item.scheduled_hours).toFixed(1)} h`, { numeric: true });
        scheduleCell(row, `${Number(item.remaining_hours).toFixed(1)} h`, { numeric: true });
    });
    const weeklyCapacity = data.capacity.reduce(
        (total, item) => total + (Number(item.available_hours) || 0),
        0
    );
    document.getElementById("schedule-weekly-total").textContent =
        `Next ${data.capacity.length} days: ` +
        `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(weeklyCapacity)} ` +
        "printer-hours available";

    renderScheduleRows("schedule-risks", data.gate_risks, (row, item) => {
        scheduleCell(row, formatScheduleDay(item.gate_due_on));
        scheduleCell(row, item.status, { status: true });
        scheduleCell(row, `${Number(item.unassigned_hours).toFixed(1)} h`, { numeric: true });
        scheduleCell(row, `${Number(item.capacity_buffer_hours).toFixed(1)} h`, { numeric: true });
        scheduleCell(row, item.late_plate_count, { numeric: true });
    });
    document.getElementById("schedule-no-risks").hidden = data.gate_risks.length > 0;

    const queueRows = data.queues.flatMap((queue) =>
        queue.tasks.map((task) => ({ queue, task }))
    );
    renderScheduleRows("schedule-queues", queueRows, (row, item) => {
        scheduleCell(row, `${item.queue.printer_name} · ${item.queue.model}`);
        scheduleCell(row, formatScheduleTime(item.task.start_at));
        scheduleCell(row, formatScheduleTime(item.task.end_at));
        scheduleCell(row, formatScheduleDay(item.task.gate_due_on));
        scheduleCell(row, item.task.name, { link: item.task.permalink_url });
    });
    document.getElementById("schedule-no-queues").hidden = queueRows.length > 0;

    renderScheduleRows("schedule-backlog", data.backlog, (row, item) => {
        scheduleCell(row, item.name, { link: item.permalink_url });
        scheduleCell(row, formatScheduleDay(item.gate_due_on));
        scheduleCell(
            row,
            item.estimated_hours === null ? "—" : `${Number(item.estimated_hours).toFixed(1)} h`,
            { numeric: true }
        );
        scheduleCell(row, item.blocked_reason);
    });
    document.getElementById("schedule-no-backlog").hidden = data.backlog.length > 0;

    const syncBanner = document.getElementById("schedule-sync-health");
    if (syncBanner && data.sync_health && typeof data.sync_health === "object") {
        const parts = [];
        let hasError = false;
        for (const [label, bucket] of [
            ["Drive catalog", data.sync_health.drive],
            ["Asana tasks", data.sync_health.asana],
        ]) {
            if (!bucket || !bucket.configured) {
                continue;
            }
            if (bucket.last_error) {
                hasError = true;
                parts.push(`${label}: sync error (${bucket.last_error})`);
            } else if (bucket.last_synced_at) {
                parts.push(`${label}: synced ${formatScheduleTime(bucket.last_synced_at)}`);
            } else {
                parts.push(`${label}: waiting for first sync`);
            }
        }
        syncBanner.hidden = parts.length === 0;
        syncBanner.dataset.state = hasError ? "error" : "ok";
        syncBanner.textContent = parts.join(" · ");
    }
}

async function loadSchedule() {
    if (scheduleInFlight) {
        return;
    }
    scheduleInFlight = true;
    const message = document.getElementById("schedule-message");
    const refresh = document.getElementById("schedule-refresh");
    refresh.disabled = true;
    message.textContent = "Loading schedule estimate…";
    try {
        const data = await fetchJson(SCHEDULE_URL, HISTORY_TIMEOUT_MS);
        if (!data || !Array.isArray(data.capacity) || !Array.isArray(data.queues) ||
            !Array.isArray(data.gate_risks) || !Array.isArray(data.backlog)) {
            throw new StatusError("the server sent a response the dashboard could not read");
        }
        renderSchedule(data);
        document.getElementById("schedule-content").hidden = false;
        const totals = data.totals || {};
        message.textContent =
            `${Number(totals.scheduled_tasks) || 0} scheduled · ` +
            `${Number(totals.backlog_tasks) || 0} unassigned or unmatched · ` +
            `${data.active_printer_count} printers counted for capacity. ` +
            `Updated ${formatScheduleTime(data.generated_at)}.`;
    } catch (error) {
        message.textContent = `Schedule unavailable: ${error.message}. Retry the schedule refresh.`;
    } finally {
        scheduleInFlight = false;
        refresh.disabled = false;
    }
}

function setDashboardView(view) {
    const activeView = ["live", "schedule", "history"].includes(view) ? view : "live";
    activeDashboardView = activeView;
    const showHistory = activeView === "history";
    for (const name of ["live", "schedule", "history"]) {
        const selected = name === activeView;
        const tab = document.getElementById(`${name}-tab`);
        document.getElementById(`${name}-view`).hidden = !selected;
        tab.classList.toggle("active", selected);
        tab.setAttribute("aria-selected", String(selected));
        tab.tabIndex = selected ? 0 : -1;
    }
    document.getElementById("layout-controls").hidden = activeView !== "live";
    const sortControls = document.getElementById("sort-controls");
    if (sortControls) {
        sortControls.hidden = activeView !== "live";
    }
    if (showHistory && appliedHistoryFilters === null) {
        submitHistorySearch();
    }
    if (showHistory) {
        refreshHealth();
    } else if (activeView === "schedule") {
        loadSchedule();
    } else {
        if (window.CameraSnapshots) {
            window.CameraSnapshots.sync(lastPrinters);
        }
        fitGridToScreen();
        if (!lastStatusAt || Date.now() - lastStatusAt >= REFRESH_INTERVAL_MS) {
            refreshStatus();
        }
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

function loadCustomOrder() {
    try {
        const raw = localStorage.getItem(CUSTOM_SORT_STORAGE_KEY);
        customSortOrder = raw ? normalizeCustomOrder(JSON.parse(raw)) : [];
    } catch {
        customSortOrder = [];
    }
}

function saveCustomOrder(order) {
    customSortOrder = normalizeCustomOrder(order);
    try {
        localStorage.setItem(CUSTOM_SORT_STORAGE_KEY, JSON.stringify(customSortOrder));
    } catch {
        // Reordering still works for the current session when storage is unavailable.
    }
}

function resetCustomOrder() {
    const defaultIds = lastPrinters.map((printer) => String(printer.id));
    saveCustomOrder(defaultIds);
    if (lastPrinters.length) {
        renderPrintersGrid(lastPrinters);
        fitGridToScreen();
    }
}

function applySort(mode) {
    const previousSort = currentSort;
    currentSort = SORT_MODES.includes(mode) ? mode : "default";
    if (currentSort === "custom" && !customSortOrder.length && lastPrinters.length) {
        const seed = sortPrinters(lastPrinters, previousSort, customSortOrder)
            .map((printer) => String(printer.id));
        saveCustomOrder(seed);
    }
    const select = document.getElementById("printer-sort");
    if (select) {
        select.value = currentSort;
    }
    const grid = document.getElementById("printers-grid");
    if (grid) {
        grid.classList.toggle("is-custom-sort", currentSort === "custom");
    }
    const customBar = document.getElementById("custom-sort-bar");
    if (customBar) {
        customBar.hidden = currentSort !== "custom";
    }
    try {
        localStorage.setItem("preferred-sort", currentSort);
    } catch {
        // Sorting still works when browser storage is unavailable.
    }
    if (lastPrinters.length) {
        renderPrintersGrid(lastPrinters);
        fitGridToScreen();
    } else {
        fitGridToScreen();
    }
}

function loadSortPreference() {
    loadCustomOrder();
    let mode = "default";
    try {
        mode = localStorage.getItem("preferred-sort") || mode;
    } catch {
        // Use the default order when browser storage is unavailable.
    }
    applySort(mode);
}

for (const button of document.querySelectorAll(".layout-btn")) {
    button.addEventListener("click", () => applyLayout(button.dataset.layout));
}
const printerSortSelect = document.getElementById("printer-sort");
if (printerSortSelect) {
    printerSortSelect.addEventListener("change", (event) => applySort(event.target.value));
}
const customSortResetBtn = document.getElementById("custom-sort-reset");
if (customSortResetBtn) {
    customSortResetBtn.addEventListener("click", resetCustomOrder);
}

function initCustomCardDrag() {
    const grid = document.getElementById("printers-grid");
    if (!grid) {
        return;
    }
    const MOUSE_DRAG_THRESHOLD_PX = 6;
    const TOUCH_HOLD_MS = 220;
    const TOUCH_SCROLL_CANCEL_PX = 10;
    const EDGE_SCROLL_ZONE_PX = 72;
    const EDGE_SCROLL_MAX_PX = 14;
    const SAME_TARGET_COOLDOWN_MS = 80;
    const INTERACTIVE_SELECTOR = "button, a, input, select, textarea, label";

    let drag = null;

    function preventTouchScroll(event) {
        if (drag && drag.active) {
            event.preventDefault();
        }
    }

    function stopAutoScroll() {
        if (drag && drag.scrollRaf) {
            window.cancelAnimationFrame(drag.scrollRaf);
            drag.scrollRaf = 0;
        }
    }

    function stepAutoScroll() {
        if (!drag || !drag.active) {
            return;
        }
        const y = drag.lastY;
        const vh = window.innerHeight;
        let delta = 0;
        if (y < EDGE_SCROLL_ZONE_PX) {
            const ratio = Math.min(1, (EDGE_SCROLL_ZONE_PX - y) / EDGE_SCROLL_ZONE_PX);
            delta = -Math.ceil(ratio * EDGE_SCROLL_MAX_PX);
        } else if (y > vh - EDGE_SCROLL_ZONE_PX) {
            const ratio = Math.min(1, (y - (vh - EDGE_SCROLL_ZONE_PX)) / EDGE_SCROLL_ZONE_PX);
            delta = Math.ceil(ratio * EDGE_SCROLL_MAX_PX);
        }
        if (delta !== 0) {
            window.scrollBy(0, delta);
            updateDropTarget(drag.lastX, drag.lastY);
            drag.scrollRaf = window.requestAnimationFrame(stepAutoScroll);
        } else {
            drag.scrollRaf = 0;
        }
    }

    function updateDropTarget(clientX, clientY) {
        if (!drag || !drag.active) {
            return;
        }
        const hit = document.elementFromPoint(clientX, clientY);
        const target = hit ? hit.closest("[data-printer-card]") : null;
        if (!target || target === drag.card || !grid.contains(target)) {
            return;
        }
        const now = Date.now();
        if (target === drag.lastSwappedTarget && now - drag.lastSwapAt < SAME_TARGET_COOLDOWN_MS) {
            return;
        }
        const relation = drag.card.compareDocumentPosition(target);
        if (relation & Node.DOCUMENT_POSITION_FOLLOWING) {
            target.after(drag.card);
        } else if (relation & Node.DOCUMENT_POSITION_PRECEDING) {
            target.before(drag.card);
        }
        drag.lastSwappedTarget = target;
        drag.lastSwapAt = now;
    }

    function activateDrag() {
        if (!drag || drag.active) {
            return;
        }
        drag.active = true;
        isDraggingCard = true;
        drag.originalOrder = Array.from(
            grid.querySelectorAll("[data-printer-card]"),
            (el) => String(el.dataset.printerId)
        );
        const rect = drag.card.getBoundingClientRect();
        const ghost = drag.card.cloneNode(true);
        ghost.classList.add("drag-ghost");
        ghost.removeAttribute("data-printer-card");
        ghost.removeAttribute("data-printer-id");
        ghost.setAttribute("aria-hidden", "true");
        for (const fig of ghost.querySelectorAll("[data-snapshot-printer]")) {
            fig.removeAttribute("data-snapshot-printer");
        }
        ghost.style.width = `${rect.width}px`;
        ghost.style.height = `${rect.height}px`;
        ghost.style.left = `${rect.left}px`;
        ghost.style.top = `${rect.top}px`;
        document.body.append(ghost);
        drag.ghost = ghost;

        drag.card.classList.add("is-drag-placeholder");
        grid.classList.add("is-reordering");
        document.body.classList.add("is-card-dragging");
        try {
            drag.card.setPointerCapture(drag.pointerId);
        } catch {
            // Pointer capture is optional; window listeners still track the drag.
        }
        window.addEventListener("touchmove", preventTouchScroll, { passive: false });
        if (drag.isTouch && navigator.vibrate) {
            try {
                navigator.vibrate(15);
            } catch {
                // Ignore vibrate errors on restricted browsers.
            }
        }
        const dx = drag.lastX - drag.startX;
        const dy = drag.lastY - drag.startY;
        ghost.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(1.02)`;
    }

    function cleanupDrag(commit) {
        if (!drag) {
            return;
        }
        const state = drag;
        drag = null;
        if (state.holdTimer) {
            window.clearTimeout(state.holdTimer);
        }
        if (state.scrollRaf) {
            window.cancelAnimationFrame(state.scrollRaf);
        }
        window.removeEventListener("pointermove", onPointerMove);
        window.removeEventListener("pointerup", onPointerEnd);
        window.removeEventListener("pointercancel", onPointerCancel);
        window.removeEventListener("keydown", onKeyDown);
        window.removeEventListener("blur", onPointerCancel);
        window.removeEventListener("touchmove", preventTouchScroll);

        if (state.active) {
            try {
                if (state.card.hasPointerCapture(state.pointerId)) {
                    state.card.releasePointerCapture(state.pointerId);
                }
            } catch {
                // Ignore if already released.
            }
            if (state.ghost) {
                state.ghost.remove();
            }
            state.card.classList.remove("is-drag-placeholder");
            grid.classList.remove("is-reordering");
            document.body.classList.remove("is-card-dragging");

            if (commit) {
                const orderedIds = Array.from(
                    grid.querySelectorAll("[data-printer-card]"),
                    (el) => String(el.dataset.printerId)
                );
                saveCustomOrder(reconcileCustomOrder(orderedIds, lastPrinters));
            } else if (state.originalOrder && state.originalOrder.length) {
                saveCustomOrder(state.originalOrder);
                pendingGridRender = true;
            }
            suppressCardClickUntil = Date.now() + 250;
            isDraggingCard = false;
            if (pendingGridRender && lastPrinters.length) {
                pendingGridRender = false;
                renderPrintersGrid(lastPrinters);
                fitGridToScreen();
            }
        }
    }

    function onPointerMove(event) {
        if (!drag || event.pointerId !== drag.pointerId) {
            return;
        }
        drag.lastX = event.clientX;
        drag.lastY = event.clientY;
        const dx = event.clientX - drag.startX;
        const dy = event.clientY - drag.startY;
        const dist = Math.hypot(dx, dy);

        if (!drag.active) {
            if (drag.isTouch) {
                if (dist > TOUCH_SCROLL_CANCEL_PX) {
                    cleanupDrag(false);
                }
                return;
            }
            if (dist >= MOUSE_DRAG_THRESHOLD_PX) {
                activateDrag();
            } else {
                return;
            }
        }

        event.preventDefault();
        drag.ghost.style.transform = `translate3d(${dx}px, ${dy}px, 0) scale(1.02)`;
        updateDropTarget(event.clientX, event.clientY);
        if (!drag.scrollRaf && (event.clientY < EDGE_SCROLL_ZONE_PX || event.clientY > window.innerHeight - EDGE_SCROLL_ZONE_PX)) {
            drag.scrollRaf = window.requestAnimationFrame(stepAutoScroll);
        } else if (event.clientY >= EDGE_SCROLL_ZONE_PX && event.clientY <= window.innerHeight - EDGE_SCROLL_ZONE_PX) {
            stopAutoScroll();
        }
    }

    function onPointerEnd(event) {
        if (!drag || event.pointerId !== drag.pointerId) {
            return;
        }
        cleanupDrag(true);
    }

    function onPointerCancel(event) {
        if (!drag) {
            return;
        }
        if (event && event.pointerId !== undefined && event.pointerId !== drag.pointerId) {
            return;
        }
        cleanupDrag(false);
    }

    function onKeyDown(event) {
        if (event.key === "Escape" && drag && drag.active) {
            event.preventDefault();
            cleanupDrag(false);
        }
    }

    grid.addEventListener("dragstart", (event) => {
        if (currentSort === "custom") {
            event.preventDefault();
        }
    });

    grid.addEventListener("contextmenu", (event) => {
        if (currentSort === "custom" && (drag || event.target.closest("[data-printer-card]"))) {
            event.preventDefault();
        }
    });

    grid.addEventListener("pointerdown", (event) => {
        if (currentSort !== "custom" || drag) {
            return;
        }
        if (event.pointerType === "mouse" && event.button !== 0) {
            return;
        }
        if (event.target.closest(INTERACTIVE_SELECTOR)) {
            return;
        }
        const card = event.target.closest("[data-printer-card]");
        if (!card || !grid.contains(card)) {
            return;
        }
        const isTouch = event.pointerType !== "mouse";
        drag = {
            card,
            pointerId: event.pointerId,
            isTouch,
            startX: event.clientX,
            startY: event.clientY,
            lastX: event.clientX,
            lastY: event.clientY,
            active: false,
            ghost: null,
            holdTimer: 0,
            scrollRaf: 0,
            lastSwappedTarget: null,
            lastSwapAt: 0,
            originalOrder: null,
        };
        if (isTouch) {
            drag.holdTimer = window.setTimeout(() => {
                if (drag && !drag.active) {
                    activateDrag();
                }
            }, TOUCH_HOLD_MS);
        }
        window.addEventListener("pointermove", onPointerMove, { passive: false });
        window.addEventListener("pointerup", onPointerEnd);
        window.addEventListener("pointercancel", onPointerCancel);
        window.addEventListener("keydown", onKeyDown);
        window.addEventListener("blur", onPointerCancel);
    });
}

initCustomCardDrag();

document.getElementById("printers-grid").addEventListener("click", (event) => {
    if (Date.now() < suppressCardClickUntil) {
        event.preventDefault();
        event.stopPropagation();
        return;
    }
    const btn = event.target.closest(".card-maintenance-btn");
    if (!btn || !window.clueAdmin) {
        return;
    }
    const id = Number(btn.dataset.maintenancePrinter);
    const printer = lastPrinters.find((item) => item.id === id);
    if (printer) {
        window.clueAdmin.openMaintenanceModal(printer);
    }
});
window.clueDashboard = { refreshStatus, loadSchedule };
document.getElementById("status-retry").addEventListener("click", refreshStatus);
document.getElementById("live-tab").addEventListener("click", () => setDashboardView("live"));
document.getElementById("history-tab").addEventListener("click", () => setDashboardView("history"));
document.getElementById("schedule-tab").addEventListener("click", () => setDashboardView("schedule"));
document.getElementById("schedule-refresh").addEventListener("click", loadSchedule);
document.querySelector(".view-tabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        return;
    }
    event.preventDefault();
    const views = ["live", "schedule", "history"];
    const current = views.findIndex((view) =>
        document.getElementById(`${view}-tab`).getAttribute("aria-selected") === "true"
    );
    const next = event.key === "Home"
        ? 0
        : event.key === "End"
            ? views.length - 1
            : (current + (event.key === "ArrowRight" ? 1 : -1) + views.length) % views.length;
    setDashboardView(views[next]);
    document.getElementById(`${views[next]}-tab`).focus();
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

loadLayoutPreference();
loadSortPreference();
window.addEventListener("resize", fitGridToScreen);
if ("ResizeObserver" in window) {
    const fitObserver = new ResizeObserver(fitGridToScreen);
    fitObserver.observe(document.querySelector(".farm-header"));
    fitObserver.observe(document.getElementById("status-banner"));
    const customBar = document.getElementById("custom-sort-bar");
    if (customBar) {
        fitObserver.observe(customBar);
    }
}
refreshStatus();
refreshHealth();
window.setInterval(() => {
    if (document.hidden) {
        return;
    }
    if (
        activeDashboardView !== "live"
        && lastStatusAt !== null
        && Date.now() - lastStatusAt < BACKGROUND_TAB_REFRESH_MS
    ) {
        return;
    }
    refreshStatus();
}, REFRESH_INTERVAL_MS);
window.setInterval(() => {
    if (!document.hidden) {
        refreshHealth();
    }
}, HEALTH_INTERVAL_MS);
window.setInterval(() => {
    if (!document.hidden) {
        renderFreshness();
    }
}, 1000);
// Browsers slow timers in background tabs; catch up as soon as the screen is shown.
document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
        refreshStatus();
        refreshHealth();
        renderFreshness();
    }
});
window.addEventListener("online", () => {
    refreshStatus();
    refreshHealth();
});
