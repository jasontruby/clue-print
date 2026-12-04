// Color schemes and the drawing underlay. Loaded in <head> so the saved
// scheme applies before first paint. Default leaves the page untouched.
(function () {
    "use strict";

    var SCHEME_KEY = "preferred-scheme";
    var UNDERLAY_KEY = "preferred-underlay";
    var SCHEMES = [
        "default", "adaptive", "dark", "light", "tokyo-night",
        "cb-dark", "cb-light", "solarized-dark", "solarized-light"
    ];
    var root = document.documentElement;
    var lightQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;

    function read(key) {
        try {
            return localStorage.getItem(key);
        } catch (error) {
            return null;
        }
    }

    function write(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch (error) {
            // The choice still applies for this visit without browser storage.
        }
    }

    function savedScheme() {
        var scheme = read(SCHEME_KEY);
        return SCHEMES.indexOf(scheme) >= 0 ? scheme : "default";
    }

    function underlayOn() {
        return read(UNDERLAY_KEY) !== "off";
    }

    function applyScheme(scheme) {
        if (scheme === "default") {
            root.removeAttribute("data-scheme");
        } else if (scheme === "adaptive") {
            root.setAttribute("data-scheme", lightQuery && lightQuery.matches ? "light" : "dark");
        } else {
            root.setAttribute("data-scheme", scheme);
        }
        root.setAttribute("data-underlay", underlayOn() ? "on" : "off");
    }

    applyScheme(savedScheme());

    if (lightQuery) {
        var follow = function () {
            if (savedScheme() === "adaptive") {
                applyScheme("adaptive");
            }
        };
        if (lightQuery.addEventListener) {
            lightQuery.addEventListener("change", follow);
        } else if (lightQuery.addListener) {
            lightQuery.addListener(follow);
        }
    }

    document.addEventListener("DOMContentLoaded", function () {
        var select = document.getElementById("scheme-select");
        var toggle = document.getElementById("underlay-toggle");
        var checkbox = document.getElementById("underlay-checkbox");
        if (!select || !toggle || !checkbox) {
            return;
        }

        function sync() {
            var scheme = savedScheme();
            select.value = scheme;
            // The underlay belongs to the agy schemes; Default has no switch.
            toggle.hidden = scheme === "default";
            checkbox.checked = underlayOn();
        }

        select.addEventListener("change", function () {
            var scheme = SCHEMES.indexOf(select.value) >= 0 ? select.value : "default";
            write(SCHEME_KEY, scheme);
            applyScheme(scheme);
            sync();
        });
        checkbox.addEventListener("change", function () {
            write(UNDERLAY_KEY, checkbox.checked ? "on" : "off");
            applyScheme(savedScheme());
        });
        sync();
    });
}());
