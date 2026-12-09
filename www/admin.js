"use strict";

const ADMIN_SESSION_URL = "/api/admin/session";
const ADMIN_PASSWORD_URL = "/api/admin/password";
const ADMIN_MAINTENANCE_URL = "/api/admin/printers/maintenance";

let pendingMaintenance = null;

function adminHeaders() {
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Admin-Request": "1",
    };
}

async function adminRequest(url, options) {
    const response = await fetch(url, {
        credentials: "same-origin",
        ...options,
        headers: adminHeaders(),
    });
    let body = {};
    try {
        body = await response.json();
    } catch (error) {
        body = {};
    }
    return { ok: response.ok, status: response.status, body };
}

function setAdminMessage(text, isError) {
    const message = document.getElementById("admin-message");
    message.textContent = text;
    message.dataset.state = isError ? "error" : "info";
}

function setMaintenanceMessage(text, isError) {
    const message = document.getElementById("maintenance-message");
    message.textContent = text;
    message.dataset.state = isError ? "error" : "info";
}

function setAdminAuthenticatedState(authenticated) {
    document.body.dataset.adminAuthenticated = authenticated ? "true" : "false";
    const openBtn = document.getElementById("admin-open");
    if (openBtn) {
        openBtn.textContent = authenticated ? "Admin (signed in)" : "Admin";
    }
}

function showAdminPanel(authenticated, passwordIsDefault) {
    setAdminAuthenticatedState(authenticated);
    const signedOut = document.getElementById("admin-signed-out");
    const signedIn = document.getElementById("admin-signed-in");
    signedOut.hidden = authenticated;
    signedIn.hidden = !authenticated;
    document.getElementById("admin-default-warning").hidden = !(
        authenticated && passwordIsDefault
    );
    const pwdDetails = document.querySelector(".admin-password-section");
    if (pwdDetails && authenticated && passwordIsDefault) {
        pwdDetails.open = true;
    }
}

function renderAdminMaintenanceList(printers, logEntries) {
    const list = document.getElementById("admin-maintenance-list");
    list.replaceChildren();
    for (const printer of printers) {
        const row = document.createElement("div");
        row.className = `admin-maintenance-row${printer.is_down ? " is-down" : ""}`;

        const info = document.createElement("div");
        info.className = "admin-maintenance-info";
        const title = document.createElement("strong");
        title.textContent = `${printer.name} (${printer.model})`;
        const meta = document.createElement("span");
        meta.className = "admin-maintenance-meta";
        meta.textContent = printer.is_down
            ? `Down${printer.reason ? ` — ${printer.reason}` : ""}`
            : "Active";
        info.append(title, meta);

        const actionBtn = document.createElement("button");
        actionBtn.type = "button";
        actionBtn.className = "admin-maintenance-toggle";
        actionBtn.textContent = printer.is_down ? "Mark Active" : "Mark Down";
        actionBtn.addEventListener("click", () => {
            openMaintenanceModal({
                id: printer.id,
                name: printer.name,
                is_down: printer.is_down,
                down_reason: printer.reason || "",
            });
        });

        row.append(info, actionBtn);
        list.append(row);
    }

    const logList = document.getElementById("admin-maintenance-log");
    logList.replaceChildren();
    if (!logEntries.length) {
        const empty = document.createElement("li");
        empty.textContent = "No maintenance changes recorded yet.";
        logList.append(empty);
        return;
    }
    const nameById = new Map(printers.map((p) => [p.id, p.name]));
    for (const entry of logEntries) {
        const li = document.createElement("li");
        const label = nameById.get(entry.printer_id) || `Printer ${entry.printer_id}`;
        const verb = entry.action === "marked_down" ? "marked Down" : "marked Active";
        const note = entry.reason ? ` — ${entry.reason}` : "";
        li.textContent = `${entry.occurred_at} · ${label} ${verb} (${entry.source})${note}`;
        logList.append(li);
    }
}

async function refreshAdminMaintenance() {
    try {
        const result = await adminRequest(ADMIN_MAINTENANCE_URL, { method: "GET" });
        if (result.status === 401) {
            showAdminPanel(false, false);
            return;
        }
        if (result.ok) {
            renderAdminMaintenanceList(
                Array.isArray(result.body.printers) ? result.body.printers : [],
                Array.isArray(result.body.log) ? result.body.log : []
            );
        }
    } catch (error) {
        setAdminMessage("Maintenance list could not be loaded.", true);
    }
}

async function refreshAdminPanel() {
    setAdminMessage("", false);
    try {
        const result = await adminRequest(ADMIN_SESSION_URL, { method: "GET" });
        if (result.status === 401 || result.body.authenticated !== true) {
            showAdminPanel(false, false);
            return false;
        }
        showAdminPanel(true, result.body.password_is_default === true);
        await refreshAdminMaintenance();
        return true;
    } catch (error) {
        showAdminPanel(false, false);
        setAdminMessage("Admin status could not be loaded.", true);
        return false;
    }
}

function openMaintenanceModal(printer) {
    if (document.body.dataset.adminAuthenticated !== "true") {
        document.getElementById("admin-open").click();
        return;
    }
    const targetDown = !printer.is_down;
    pendingMaintenance = {
        id: printer.id,
        name: printer.name,
        targetDown,
    };
    const dialog = document.getElementById("maintenance-dialog");
    document.getElementById("maintenance-dialog-title").textContent = targetDown
        ? `Mark ${printer.name} Down`
        : `Mark ${printer.name} Active`;
    document.getElementById("maintenance-dialog-desc").textContent = targetDown
        ? "Marking a printer Down dims its card and excludes it from active capacity estimates. No printer commands are sent."
        : "Marking a printer Active restores it to active farm counts and schedule capacity.";
    const input = document.getElementById("maintenance-reason");
    input.value = targetDown ? (printer.down_reason || "") : "";
    input.placeholder = targetDown
        ? "e.g., Nozzle clog, waiting on part"
        : "Optional resolution note (e.g., Replaced hotend)";
    document.getElementById("maintenance-submit").textContent = targetDown
        ? "Mark Down"
        : "Mark Active";
    setMaintenanceMessage("", false);
    if (!dialog.open) {
        dialog.showModal();
    }
    input.focus();
}

function clearAdminFields() {
    document.getElementById("admin-sign-in").reset();
    document.getElementById("admin-change").reset();
}

document.getElementById("admin-open").addEventListener("click", async () => {
    clearAdminFields();
    await refreshAdminPanel();
    document.getElementById("admin-dialog").showModal();
    const focusTarget = document.getElementById("admin-signed-out").hidden
        ? document.getElementById("admin-close")
        : document.getElementById("admin-password");
    focusTarget.focus();
});

document.getElementById("admin-close").addEventListener("click", () => {
    document.getElementById("admin-dialog").close();
});

document.getElementById("admin-dialog").addEventListener("close", () => {
    clearAdminFields();
    setAdminMessage("", false);
    document.getElementById("admin-open").focus();
});

document.getElementById("maintenance-close").addEventListener("click", () => {
    document.getElementById("maintenance-dialog").close();
});
document.getElementById("maintenance-cancel").addEventListener("click", () => {
    document.getElementById("maintenance-dialog").close();
});
document.getElementById("maintenance-dialog").addEventListener("close", () => {
    pendingMaintenance = null;
    setMaintenanceMessage("", false);
});

document.getElementById("maintenance-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!pendingMaintenance) {
        return;
    }
    const button = document.getElementById("maintenance-submit");
    button.disabled = true;
    setMaintenanceMessage("", false);
    try {
        const result = await adminRequest(
            `/api/admin/printers/${pendingMaintenance.id}/maintenance`,
            {
                method: "POST",
                body: JSON.stringify({
                    is_down: pendingMaintenance.targetDown,
                    reason: document.getElementById("maintenance-reason").value,
                }),
            }
        );
        if (result.status === 401) {
            showAdminPanel(false, false);
            document.getElementById("maintenance-dialog").close();
            setAdminMessage("Admin session expired. Sign in again.", true);
            return;
        }
        if (!result.ok) {
            setMaintenanceMessage(result.body.error || "Unable to update status.", true);
            return;
        }
        document.getElementById("maintenance-dialog").close();
        if (document.getElementById("admin-dialog").open) {
            await refreshAdminMaintenance();
        }
        if (window.clueDashboard) {
            window.clueDashboard.refreshStatus();
            if (!document.getElementById("schedule-view").hidden) {
                window.clueDashboard.loadSchedule();
            }
        }
    } catch (error) {
        setMaintenanceMessage("Unable to reach the dashboard server.", true);
    } finally {
        button.disabled = false;
    }
});

document.getElementById("admin-sign-in").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = document.getElementById("admin-sign-in-button");
    button.disabled = true;
    setAdminMessage("", false);
    try {
        const result = await adminRequest(ADMIN_SESSION_URL, {
            method: "POST",
            body: JSON.stringify({
                password: document.getElementById("admin-password").value,
            }),
        });
        if (!result.ok) {
            setAdminMessage(result.body.error || "Sign-in failed.", true);
            return;
        }
        clearAdminFields();
        showAdminPanel(true, result.body.password_is_default === true);
        await refreshAdminMaintenance();
    } catch (error) {
        setAdminMessage("Admin sign-in could not reach the dashboard.", true);
    } finally {
        button.disabled = false;
    }
});

document.getElementById("admin-change").addEventListener("submit", async (event) => {
    event.preventDefault();
    const next = document.getElementById("admin-new").value;
    const confirm = document.getElementById("admin-confirm").value;
    if (next !== confirm) {
        setAdminMessage("New password entries did not match.", true);
        return;
    }
    const button = document.getElementById("admin-change-button");
    button.disabled = true;
    setAdminMessage("", false);
    try {
        const result = await adminRequest(ADMIN_PASSWORD_URL, {
            method: "POST",
            body: JSON.stringify({
                previous_password: document.getElementById("admin-previous").value,
                new_password: next,
            }),
        });
        if (result.status === 401) {
            showAdminPanel(false, false);
            setAdminMessage(result.body.error || "Sign in again.", true);
            return;
        }
        if (!result.ok) {
            setAdminMessage(result.body.error || "Password was not changed.", true);
            return;
        }
        clearAdminFields();
        showAdminPanel(false, false);
        setAdminMessage("Password changed. Sign in with the new password.", false);
        document.getElementById("admin-password").focus();
    } catch (error) {
        setAdminMessage("Password change could not reach the dashboard.", true);
    } finally {
        button.disabled = false;
    }
});

document.getElementById("admin-sign-out").addEventListener("click", async () => {
    const button = document.getElementById("admin-sign-out");
    button.disabled = true;
    try {
        await adminRequest(ADMIN_SESSION_URL, { method: "DELETE" });
        clearAdminFields();
        showAdminPanel(false, false);
        setAdminMessage("Signed out.", false);
    } catch (error) {
        setAdminMessage("Sign-out could not reach the dashboard.", true);
    } finally {
        button.disabled = false;
    }
});

window.clueAdmin = { openMaintenanceModal, refreshAdminPanel };

// Silently check whether this browser already holds a local admin session.
adminRequest(ADMIN_SESSION_URL, { method: "GET" })
    .then((result) => {
        setAdminAuthenticatedState(Boolean(result.ok && result.body.authenticated === true));
    })
    .catch(() => {
        setAdminAuthenticatedState(false);
    });
