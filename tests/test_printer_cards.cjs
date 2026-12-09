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
