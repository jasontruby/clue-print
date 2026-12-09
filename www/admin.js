"use strict";

const ADMIN_SESSION_URL = "/api/admin/session";
const ADMIN_PASSWORD_URL = "/api/admin/password";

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

function showAdminPanel(authenticated, passwordIsDefault) {
    const signedOut = document.getElementById("admin-signed-out");
    const signedIn = document.getElementById("admin-signed-in");
    signedOut.hidden = authenticated;
    signedIn.hidden = !authenticated;
    document.getElementById("admin-default-warning").hidden = !(
        authenticated && passwordIsDefault
    );
}

async function refreshAdminPanel() {
    setAdminMessage("", false);
    try {
        const result = await adminRequest(ADMIN_SESSION_URL, { method: "GET" });
        if (result.status === 401 || result.body.authenticated !== true) {
            showAdminPanel(false, false);
            return;
        }
        showAdminPanel(true, result.body.password_is_default === true);
    } catch (error) {
        showAdminPanel(false, false);
        setAdminMessage("Admin status could not be loaded.", true);
    }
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
        ? document.getElementById("admin-previous")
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
        document.getElementById("admin-previous").focus();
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
