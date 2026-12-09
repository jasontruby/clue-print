const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "www", "snapshots.js"), "utf8");
const placeholder = "assets/cursed-benchy.jpg";
const settle = () => new Promise((resolve) => setImmediate(resolve));

function harness(fetcher) {
    const figures = new Map();
    const requests = [];
    const revoked = [];
    const events = {};
    let now = Date.parse("2026-12-04T12:00:00Z");
    let urlCount = 0;
    const live = { hidden: false };
    const document = {
        hidden: false,
        getElementById: () => live,
        querySelector: (selector) => figures.get(Number(selector.match(/"(\d+)"/)[1])),
        addEventListener: (name, handler) => { events[name] = handler; },
    };
    const window = {
        setTimeout, clearTimeout,
        addEventListener: (name, handler) => { events[name] = handler; },
    };
    class Clock extends Date {
        static now() { return now; }
    }
    class DecodedImage {
        async decode() {}
    }
    const response = (status = 200) => ({
        ok: status === 200, status,
        headers: { get: (name) => name === "ETag" ? '"image-etag"' : "image/jpeg" },
        blob: async () => ({ size: 100 }),
    });
    const context = {
        window, document, Date: Clock, AbortController, Image: DecodedImage,
        URL: {
            createObjectURL: () => `blob:mock-${++urlCount}`,
            revokeObjectURL: (url) => revoked.push(url),
        },
        fetch: async (url, options) => {
            requests.push({ url, options });
            return fetcher ? fetcher(url, options, response) : response();
        },
    };
    vm.runInNewContext(source, context);
    return {
        document, live, requests, revoked, events,
        advance: () => { now += 15001; },
        sync(printers) {
            for (const printer of printers) {
                // app.js rebuilds cards on each status update.
                const image = { src: placeholder, getAttribute() { return this.src; } };
                const caption = { textContent: "" };
                figures.set(printer.id, {
                    image, caption,
                    querySelector: (selector) => selector === "img" ? image : caption,
                });
            }
            window.CameraSnapshots.sync(printers);
        },
        figure: (id) => figures.get(id),
    };
}

function printer(id, state = "printing", available = true) {
    return {
        id, name: `Printer ${id}`, job_name: "plate", state,
        snapshot: {
            enabled: true, available,
            kind: state === "finished" ? "completion" : "live",
            captured_at: "2026-12-04T12:00:00Z",
        },
    };
}

test("missing finished photo uses Benchy, never a cached running frame", async () => {
    const app = harness();
    app.sync([printer(1)]);
    await settle();
    assert.equal(app.figure(1).image.src, "blob:mock-1");
    app.sync([printer(1, "finished", false)]);
    assert.equal(app.figure(1).image.src, placeholder);
    assert.match(app.figure(1).caption.textContent, /no completion photo captured/);
    assert.match(app.figure(1).image.alt, /not a camera capture/);
    assert.equal(app.requests.length, 1);
});

test("image requests are serialized even while cards are rebuilt", async () => {
    const pending = [];
    const app = harness((url, options, response) => new Promise((resolve) => {
        pending.push(() => resolve(response()));
    }));
    const printers = [printer(1), printer(2), printer(3)];
    app.sync(printers);
    app.sync(printers);
    assert.equal(app.requests.length, 1);
    pending.shift()();
    await settle();
    assert.equal(app.requests.length, 2);
    pending.shift()();
    await settle();
    assert.equal(app.requests.length, 3);
    pending.shift()();
    await settle();
    assert.deepEqual(app.requests.map((request) => request.url), [
        "/api/printers/1/snapshot.jpg", "/api/printers/2/snapshot.jpg",
        "/api/printers/3/snapshot.jpg",
    ]);
    assert.equal(app.figure(3).image.src, "blob:mock-3");
});

test("rebuilding cards reuses decoded URLs and conditional responses", async () => {
    let count = 0;
    const app = harness((url, options, response) => response(++count === 1 ? 200 : 304));
    app.sync([printer(1)]);
    await settle();
    app.sync([printer(1)]);
    assert.equal(app.requests.length, 1);
    assert.equal(app.figure(1).image.src, "blob:mock-1");
    app.advance();
    app.sync([printer(1)]);
    await settle();
    assert.equal(app.requests[1].options.headers["If-None-Match"], '"image-etag"');
    assert.equal(app.figure(1).image.src, "blob:mock-1");
    assert.equal(app.revoked.length, 0);
});

test("a completion image is fetched without reusing the live ETag", async () => {
    const app = harness();
    app.sync([printer(1)]);
    await settle();
    app.advance();
    app.sync([printer(1, "finished")]);
    await settle();
    assert.equal(app.requests[1].options.headers["If-None-Match"], undefined);
    assert.equal(app.figure(1).image.src, "blob:mock-2");
    assert.match(app.figure(1).caption.textContent, /Completion photo/);
    assert.deepEqual(app.revoked, ["blob:mock-1"]);
});

test("disabled capture, hidden document and hidden Live view issue no requests", async () => {
    const app = harness();
    const disabled = printer(1);
    disabled.snapshot.enabled = false;
    app.sync([disabled]);
    assert.match(app.figure(1).caption.textContent, /capture disabled/);
    app.document.hidden = true;
    app.sync([printer(1)]);
    app.document.hidden = false;
    app.live.hidden = true;
    app.sync([printer(1)]);
    await settle();
    assert.equal(app.requests.length, 0);
    app.live.hidden = false;
    app.sync([printer(1)]);
    await settle();
    assert.equal(app.requests.length, 1);
});

test("request failures are visible and page exit revokes cached images", async () => {
    let fail = false;
    const app = harness((url, options, response) => response(fail ? 504 : 200));
    app.sync([printer(1)]);
    await settle();
    fail = true;
    app.advance();
    app.sync([printer(1)]);
    await settle();
    assert.equal(app.figure(1).image.src, "blob:mock-1");
    assert.match(app.figure(1).caption.textContent, /HTTP 504/);
    app.events.pagehide();
    assert.deepEqual(app.revoked, ["blob:mock-1"]);
});
