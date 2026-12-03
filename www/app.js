"use strict";

const STATUS_URL = "/api/status/printers";
const REFRESH_INTERVAL_MS = 5000;
const LAYOUTS = ["auto", "1x1", "2x1", "2x2", "3x1", "4x1"];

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
