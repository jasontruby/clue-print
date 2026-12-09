const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

class Element {
    constructor(tag) {
        this.tag = tag;
        this.children = [];
        this.attributes = {};
        this.dataset = {};
        this.style = {};
        this.textContent = "";
    }
    append(...children) { this.children.push(...children); }
    setAttribute(name, value) { this.attributes[name] = value; }
    set innerHTML(value) { throw new Error("Card text must not be inserted as HTML"); }
}

const source = fs.readFileSync(path.join(__dirname, "..", "www", "app.js"), "utf8");
// Load the real render functions without starting polling or registering the page controls.
const bootstrap = source.indexOf('\nfor (const button of document.querySelectorAll(".layout-btn"))');
assert.ok(bootstrap > 0);
const context = vm.createContext({ document: { createElement: (tag) => new Element(tag) } });
vm.runInContext(source.slice(0, bootstrap), context);
const card = (printer) => context.createPrinterCard({ id: 1, name: "Printer", ...printer });
const text = (element) => [element.textContent, ...element.children.map(text)].join(" ");
const elements = (element) => [element, ...element.children.flatMap(elements)];

test("offline cards show actionable connection failures without telemetry", () => {
    const result = card({
        online: false, state: "offline", nozzle_temp: 0,
        connection: {
            code: "authentication_failed", label: "Login rejected",
            detail: "Verify the LAN access code locally.", last_report_age_seconds: null,
        },
    });
    assert.match(text(result), /Login rejected/);
    assert.match(text(result), /Verify the LAN access code locally/);
    assert.doesNotMatch(text(result), /Nozzle|Bed|0°C/);
    assert.equal(result.attributes["aria-label"], "Printer: Offline");
});

test("connected printers without a report do not look idle or show zero readings", () => {
    const result = card({
        online: true, state: "idle", last_updated: null,
        connection: { code: "waiting_report", label: "Awaiting report", detail: "Verify the serial locally." },
    });
    assert.match(text(result), /No report/);
    assert.match(text(result), /Awaiting report/);
    assert.doesNotMatch(text(result), /Idle|Nozzle|Bed/);
    assert.equal(result.attributes["aria-label"], "Printer: No report");
});

test("stale reports keep last-known readings but prominently explain their age", () => {
    const result = card({
        online: true, state: "printing", nozzle_temp: 210, bed_temp: 60,
        last_updated: "2026-12-06T12:00:00Z",
        connection: {
            code: "stale_report", label: "Reports delayed", detail: "Displayed readings may be old.",
            last_report_age_seconds: 180,
        },
    });
    assert.match(text(result), /Reports delayed/);
    assert.match(text(result), /Last report 3 min ago/);
    assert.match(text(result), /210°C/);
});

test("healthy and legacy payloads preserve the existing card behavior", () => {
    const result = card({
        online: true, state: "idle", nozzle_temp: 22, bed_temp: 20,
        last_updated: "2026-12-06T12:00:00Z",
        connection: { code: "reporting", label: "Reporting" },
    });
    assert.match(text(result), /Idle/);
    assert.match(text(result), /22°C/);
    assert.equal(elements(result).filter((item) => item.className === "printer-note connection-note").length, 0);
    assert.match(text(card({ online: false })), /Not reporting. Check power and network/);
});

test("diagnostic messages are rendered as text, never executable markup", () => {
    const message = "<img src=x onerror=alert(1)>";
    const result = card({
        online: false,
        connection: { code: "connection_failed", label: "Connection failed", detail: message },
    });
    assert.ok(text(result).includes(message));
    const note = elements(result).find((item) => item.className === "printer-note connection-note");
    assert.ok(note);
    assert.equal(elements(note).filter((item) => item.tag === "img").length, 0);
    const images = elements(result).filter((item) => item.tag === "img");
    assert.equal(images.length, 1);
    assert.equal(images[0].src, "assets/cursed-benchy.jpg");
});

test("sortPrinters orders printers accurately across status and metadata modes", () => {
    const fleet = [
        { id: 1, name: "Zeta", model: "X1E", online: true, state: "idle", is_down: false },
        { id: 2, name: "Alpha", model: "P1S", online: true, state: "printing", progress_pct: 40, remaining_mins: 45, is_down: false },
        { id: 3, name: "Gamma", model: "P1S", online: false, state: "offline", is_down: false },
        { id: 4, name: "Beta", model: "H2D", online: true, state: "error", is_down: false },
        { id: 5, name: "Delta", model: "X1E", online: true, state: "printing", progress_pct: 85, remaining_mins: 12, is_down: false },
        { id: 6, name: "Omega", model: "H2C", online: false, state: "offline", is_down: true },
    ];

    const ids = (mode) => Array.from(context.sortPrinters(fleet, mode), (p) => p.id);
    const names = (mode) => Array.from(context.sortPrinters(fleet, mode), (p) => p.name);
    const models = (mode) => Array.from(context.sortPrinters(fleet, mode), (p) => p.model);

    assert.deepEqual(ids("default"), [1, 2, 3, 4, 5, 6]);
    assert.deepEqual(ids("attention"), [4, 6, 3, 2, 5, 1]);
    assert.deepEqual(ids("printing"), [5, 2, 1, 4, 3, 6]);
    assert.deepEqual(ids("finishing"), [5, 2, 1, 4, 3, 6]);
    assert.deepEqual(ids("idle"), [1, 2, 5, 4, 3, 6]);
    assert.deepEqual(ids("down"), [6, 4, 3, 2, 5, 1]);
    assert.deepEqual(names("name"), ["Alpha", "Beta", "Delta", "Gamma", "Omega", "Zeta"]);
    assert.deepEqual(models("model"), ["H2C", "H2D", "P1S", "P1S", "X1E", "X1E"]);
});

test("custom sort order preserves browser layout and handles fleet changes cleanly", () => {
    const fleet = [
        { id: 1, name: "One", online: true, state: "idle" },
        { id: 2, name: "Two", online: true, state: "printing" },
        { id: 3, name: "Three", online: false, state: "offline" },
        { id: 4, name: "Four", online: true, state: "idle" },
    ];

    assert.deepEqual(
        Array.from(context.normalizeCustomOrder([3, "1", 3, "", null, undefined, " 2 "])),
        ["3", "1", "2"]
    );

    // Saved order includes a removed printer (99) and omits a newly added printer (4).
    const sorted = Array.from(
        context.sortPrinters(fleet, "custom", ["99", "3", "1", "2"]),
        (p) => p.id
    );
    assert.deepEqual(sorted, [3, 1, 2, 4]);

    // Empty custom order falls back to config order.
    assert.deepEqual(
        Array.from(context.sortPrinters(fleet, "custom", []), (p) => p.id),
        [1, 2, 3, 4]
    );

    // Reconcile drops removed IDs and appends new fleet IDs in config order.
    assert.deepEqual(
        Array.from(context.reconcileCustomOrder(["99", "3", "1", "3"], fleet)),
        ["3", "1", "2", "4"]
    );
});
