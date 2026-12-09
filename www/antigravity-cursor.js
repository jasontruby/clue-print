"use strict";

(() => {
    let canvas = document.getElementById("antigravity-bg");
    if (canvas && canvas.dataset.initialized === "true") {
        return;
    }
    if (!canvas) {
        canvas = document.createElement("canvas");
        canvas.id = "antigravity-bg";
    }
    // Keep the canvas out of document flow even when the browser cached older CSS.
    Object.assign(canvas.style, {
        position: "fixed",
        inset: "0",
        width: "100%",
        height: "100%",
        zIndex: "0",
        pointerEvents: "none",
        display: "block",
    });
    document.body.prepend(canvas);
    canvas.setAttribute("aria-hidden", "true");
    const context = canvas.getContext("2d");
    if (!context) {
        console.warn("Antigravity background unavailable: Canvas 2D is not supported.");
        return;
    }
    canvas.dataset.initialized = "true";

    const FRAME_INTERVAL = 1000 / 30;
    const rings = 14;
    const particlesPerRing = 45;
    const baseRadius = 120;
    const ringThickness = 340;
    const particleSize = 2.0;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const particles = [];
    for (let ring = 0; ring < rings; ring += 1) {
        const points = [];
        for (let index = 0; index < particlesPerRing; index += 1) {
            const angle = (index / particlesPerRing) * Math.PI * 2 + ring * 0.08;
            points.push({ x: Math.cos(angle), y: Math.sin(angle) });
        }
        particles.push(points);
    }

    let width = 0;
    let height = 0;
    let centerX = 0;
    let centerY = 0;
    let targetX = 0;
    let targetY = 0;
    let rippleTimer = 0;
    let lastFrameTime = 0;
    let rafId = null;
    let enabled = true;
    try {
        enabled = localStorage.getItem("antigravity-cursor") !== "off";
    } catch {
        // The toggle still works for this page when browser storage is unavailable.
    }

    function draw() {
        if (!enabled) {
            return;
        }
        context.clearRect(0, 0, width, height);
        const breathing = Math.sin(rippleTimer * 0.7) * 6;
        for (let ring = 0; ring < rings; ring += 1) {
            const fraction = ring / (rings - 1);
            const ripple = Math.sin(rippleTimer * 1.5 - fraction * Math.PI * 2) * 9;
            const radius = baseRadius + fraction * ringThickness + breathing + ripple;
            for (const point of particles[ring]) {
                context.fillRect(
                    centerX + point.x * radius - particleSize / 2,
                    centerY + point.y * radius - particleSize / 2,
                    particleSize,
                    particleSize
                );
            }
        }
    }

    function updateColor() {
        context.fillStyle = window.getComputedStyle(document.body).color;
        context.globalAlpha = 0.16;
    }

    function resize() {
        const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        width = window.innerWidth;
        height = window.innerHeight;
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
        context.setTransform(dpr, 0, 0, dpr, 0, 0);
        centerX = targetX = width / 2;
        centerY = targetY = height / 2;
        updateColor();
        draw();
    }

    function frame(timestamp) {
        rafId = window.requestAnimationFrame(frame);
        if (timestamp - lastFrameTime < FRAME_INTERVAL) {
            return;
        }
        // Bound a stalled foreground frame without accelerating after tab suspension.
        const dt = lastFrameTime === 0
            ? FRAME_INTERVAL / 1000
            : Math.min((timestamp - lastFrameTime) / 1000, 0.1);
        lastFrameTime = timestamp;
        rippleTimer += dt;
        const easing = 1 - Math.pow(1 - 0.06, dt * 60);
        centerX += (targetX - centerX) * easing;
        centerY += (targetY - centerY) * easing;
        draw();
    }

    function stop() {
        if (rafId !== null) {
            window.cancelAnimationFrame(rafId);
            rafId = null;
        }
    }

    function start() {
        if (enabled && !document.hidden && !reducedMotion.matches && rafId === null) {
            lastFrameTime = 0;
            rafId = window.requestAnimationFrame(frame);
        }
    }

    window.addEventListener("pointermove", (event) => {
        targetX = event.clientX;
        targetY = event.clientY;
    }, { passive: true });
    document.documentElement.addEventListener("pointerleave", () => {
        targetX = width / 2;
        targetY = height / 2;
    }, { passive: true });
    window.addEventListener("resize", resize, { passive: true });
    document.addEventListener("visibilitychange", () => {
        if (document.hidden) {
            stop();
        } else {
            lastFrameTime = 0;
            start();
        }
    });
    reducedMotion.addEventListener("change", () => {
        stop();
        if (reducedMotion.matches) {
            rippleTimer = 0;
            centerX = width / 2;
            centerY = height / 2;
            draw();
        } else {
            start();
        }
    });
    new MutationObserver(() => {
        updateColor();
        if (reducedMotion.matches || document.hidden) {
            draw();
        }
    }).observe(document.documentElement, {
        attributes: true,
        attributeFilter: ["data-scheme"],
    });

    const toggle = document.getElementById("antigravity-cursor");
    if (toggle) {
        toggle.checked = enabled;
        toggle.addEventListener("change", () => {
            enabled = toggle.checked;
            try {
                localStorage.setItem("antigravity-cursor", enabled ? "on" : "off");
            } catch {
                // Keep the current choice when browser storage cannot save it.
            }
            stop();
            canvas.style.display = enabled ? "block" : "none";
            if (enabled) {
                resize();
                start();
            }
        });
    }
    canvas.style.display = enabled ? "block" : "none";
    resize();
    start();
})();
