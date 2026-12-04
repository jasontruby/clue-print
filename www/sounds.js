"use strict";

// Optional audio cues. Off by default; the choice is kept in this browser only.
(function () {
    const STORAGE_KEY = "sound-alerts";
    const ALERT_STATES = ["error", "offline", "paused"];
    const ACTIVE_STATES = ["printing", "paused"];
    const BELL_URL = "assets/sounds/bell.mp3";
    const CHEER_URL = "assets/sounds/cheer.mp3";

    let enabled = false;
    let previousStates = null;
    let bell = null;
    let cheer = null;

    function readPreference() {
        try {
            return localStorage.getItem(STORAGE_KEY) === "on";
        } catch {
            return false;
        }
    }

    function writePreference(value) {
        try {
            localStorage.setItem(STORAGE_KEY, value ? "on" : "off");
        } catch {
            // The toggle still works for this page when browser storage is unavailable.
        }
    }

    function clip(url) {
        const audio = new Audio(url);
        audio.preload = "auto";
        return audio;
    }

    function play(audio) {
        try {
            audio.currentTime = 0;
            const result = audio.play();
            if (result && typeof result.catch === "function") {
                // Browsers block audio until the page has been clicked once.
                result.catch(() => {});
            }
        } catch {
            // A missing or unsupported clip must never break the dashboard.
        }
    }

    function ensureClips() {
        if (!bell) {
            bell = clip(BELL_URL);
            cheer = clip(CHEER_URL);
        }
    }

    function setEnabled(value, preview) {
        enabled = value;
        writePreference(value);
        if (value) {
            ensureClips();
            if (preview) {
                play(bell);
            }
        }
    }

    // Compare this poll with the last one: a finished print cheers, a printer
    // that newly needs attention rings the bell. One of each at most per poll.
    function notify(printers, stateOf) {
        const current = new Map();
        for (const printer of printers) {
            current.set(String(printer.id), stateOf(printer));
        }
        const before = previousStates;
        previousStates = current;
        if (!before || !enabled) {
            return;
        }
        let finished = false;
        let attention = false;
        for (const [id, state] of current) {
            const prior = before.get(id);
            if (prior === undefined || prior === state) {
                continue;
            }
            if (state === "finished" && ACTIVE_STATES.includes(prior)) {
                finished = true;
            } else if (ALERT_STATES.includes(state)) {
                attention = true;
            }
        }
        ensureClips();
        if (finished && attention) {
            cheer.addEventListener("ended", () => play(bell), { once: true });
            play(cheer);
        } else if (finished) {
            play(cheer);
        } else if (attention) {
            play(bell);
        }
    }

    function init() {
        const toggle = document.getElementById("sound-alerts");
        enabled = readPreference();
        if (!toggle) {
            return;
        }
        toggle.checked = enabled;
        toggle.addEventListener("change", () => setEnabled(toggle.checked, true));
    }

    window.clueSounds = { notify, isEnabled: () => enabled };
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
