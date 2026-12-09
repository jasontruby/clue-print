"use strict";

(() => {
    const PLACEHOLDER = "assets/cursed-benchy.jpg";
    const REFRESH_MS = 15000;
    const cache = new Map();
    let printers = [];
    let busy = false;
    let controller = null;
    let closed = false;
    const errors = {
        timeout: "Capture timed out",
        invalid_frame: "Camera returned an invalid image",
        incomplete_frame: "Camera image was incomplete",
        capture_failed: "Camera capture failed",
        unsupported_model: "Camera model is not supported",
        invalid_config: "Camera configuration needs checking on the host",
        cache_evicted: "Image removed to stay within the RAM limit",
        cache_limit: "Image exceeded the RAM limit",
        completion_storage_failed: "Completion photo storage failed; check host logs",
        completion_identity_unavailable: "Waiting for a recorded completed print",
    };

    function compatible(entry, printer) {
        const metadata = printer.snapshot || {};
        return entry && metadata.available && entry.kind === metadata.kind &&
            (entry.kind !== "completion" || entry.job === printer.job_name);
    }

    function render(printer) {
        const figure = document.querySelector(`[data-snapshot-printer="${Number(printer.id)}"]`);
        if (!figure) {
            return;
        }
        const metadata = printer.snapshot || {};
        const entry = cache.get(printer.id);
        const hasImage = compatible(entry, printer);
        const image = figure.querySelector("img");
        const source = hasImage ? entry.url : PLACEHOLDER;
        if (image.getAttribute("src") !== source) {
            image.src = source;
        }
        image.alt = hasImage
            ? `${entry.kind === "completion" ? "Completion photo" : "Last camera snapshot"} of ${printer.name}`
            : "Placeholder: a cursed Benchy on a build plate, not a camera capture";
        const label = figure.querySelector("figcaption");
        let text = hasImage
            ? `${entry.kind === "completion" ? "Completion photo" : "Camera snapshot"} · ` +
              `${Math.max(0, Math.floor((Date.now() - Date.parse(entry.capturedAt)) / 1000))}s ago`
            : printer.state === "finished"
                ? "Placeholder · no completion photo captured"
                : "Placeholder · no camera image captured";
        if (!metadata.enabled) {
            text += " · capture disabled";
        } else if (metadata.last_error) {
            text += ` · ${errors[metadata.last_error] || "Capture unavailable"}`;
        } else if (entry && entry.error) {
            text += ` · ${entry.error}`;
        } else if (metadata.stale && hasImage) {
            text += " · last image (stale)";
        }
        label.textContent = text;
    }

    async function refresh() {
        if (busy || closed || document.hidden || document.getElementById("live-view").hidden) {
            return;
        }
        busy = true;
        try {
            for (const printer of printers) {
                if (closed || document.hidden || document.getElementById("live-view").hidden) {
                    break;
                }
                const metadata = printer.snapshot || {};
                if (!metadata.enabled || !metadata.available) {
                    continue;
                }
                const entry = cache.get(printer.id);
                if (entry && Date.now() - entry.attemptedAt < REFRESH_MS) {
                    continue;
                }
                const next = { ...entry, attemptedAt: Date.now() };
                cache.set(printer.id, next);
                controller = new AbortController();
                const timer = window.setTimeout(() => controller.abort(), 4000);
                let newUrl = null;
                try {
                    const response = await fetch(`/api/printers/${Number(printer.id)}/snapshot.jpg`, {
                        cache: "no-store",
                        signal: controller.signal,
                        headers: compatible(entry, printer) && entry.etag
                            ? { "If-None-Match": entry.etag } : {},
                    });
                    if (response.status === 304 && compatible(entry, printer)) {
                        next.capturedAt = metadata.captured_at;
                        next.error = "";
                    } else {
                        if (!response.ok || !response.headers.get("Content-Type")?.startsWith("image/jpeg")) {
                            throw new Error(`Snapshot unavailable (HTTP ${response.status})`);
                        }
                        const blob = await response.blob();
                        if (blob.size > 2 * 1024 * 1024) {
                            throw new Error("Camera image exceeds the size limit");
                        }
                        newUrl = URL.createObjectURL(blob);
                        const decoded = new Image();
                        decoded.src = newUrl;
                        await decoded.decode();
                        const current = printers.find((item) => item.id === printer.id);
                        if (closed || !current || current.snapshot?.kind !== metadata.kind ||
                            current.job_name !== printer.job_name) {
                            URL.revokeObjectURL(newUrl);
                            newUrl = null;
                            continue;
                        }
                        Object.assign(next, {
                            url: newUrl, capturedAt: metadata.captured_at,
                            etag: response.headers.get("ETag"), kind: metadata.kind,
                            job: printer.job_name, error: "",
                        });
                        newUrl = null;
                        render(current);
                        if (entry && entry.url) {
                            URL.revokeObjectURL(entry.url);
                        }
                    }
                } catch (error) {
                    if (newUrl) {
                        URL.revokeObjectURL(newUrl);
                    }
                    if (!closed && !document.hidden) {
                        next.error = error.name === "AbortError"
                            ? "Snapshot request timed out" : error.message;
                    }
                } finally {
                    window.clearTimeout(timer);
                    controller = null;
                }
                const current = printers.find((item) => item.id === printer.id);
                if (current) {
                    render(current);
                }
            }
        } finally {
            busy = false;
        }
    }

    function sync(current) {
        printers = current;
        const ids = new Set(printers.map((printer) => printer.id));
        for (const [id, entry] of cache) {
            if (!ids.has(id)) {
                if (entry.url) {
                    URL.revokeObjectURL(entry.url);
                }
                cache.delete(id);
            }
        }
        printers.forEach(render);
        refresh();
    }

    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            controller?.abort();
        } else {
            refresh();
        }
    });
    window.addEventListener("pagehide", () => {
        closed = true;
        controller?.abort();
        for (const entry of cache.values()) {
            if (entry.url) {
                URL.revokeObjectURL(entry.url);
            }
        }
        cache.clear();
    });
    window.addEventListener("pageshow", () => {
        closed = false;
        sync(printers);
    });
    window.CameraSnapshots = { sync };
})();
